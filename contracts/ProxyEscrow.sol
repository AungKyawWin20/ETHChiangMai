// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

interface IArbitratorV2 {
    function createDispute(
        uint256 _numberOfChoices,
        bytes calldata _extraData
    ) external payable returns (uint256 disputeID);

    function arbitrationCost(
        bytes calldata _extraData
    ) external view returns (uint256 cost);
}

interface IArbitrableV2 {
    event DisputeRequest(
        IArbitratorV2 indexed _arbitrator,
        uint256 indexed _arbitratorDisputeID,
        uint256 _externalDisputeID,
        uint256 _templateId,
        string _templateUri
    );

    event Ruling(
        IArbitratorV2 indexed _arbitrator,
        uint256 indexed _disputeID,
        uint256 _ruling
    );

    function rule(uint256 _disputeID, uint256 _ruling) external;
}

interface IDisputeTemplateRegistry {
    function setDisputeTemplate(
        string memory _templateTag,
        string memory _templateData,
        string memory _templateDataMappings
    ) external returns (uint256 templateId);
}

interface IEvidenceModule {
    function submitEvidence(
        uint256 _evidenceGroupID,
        string calldata _evidence
    ) external;
}

/**
 * @title ProxyEscrow
 * @notice Censorship-resistant VPN escrow protected by real Kleros V2 arbitration
 *         on Arbitrum Sepolia (IArbitrableV2).
 *
 *         Flow:
 *         1. Buyer locks ETH via createOrder() or createOrderForTelegram().
 *            A 24-hour challenge window starts.
 *         2. Happy path ($0 Kleros fees):
 *            - buyerConfirm(orderId) releases funds immediately to operator, OR
 *            - claimAfterTimeout(orderId) releases funds after 24 hours.
 *         3. Dispute path:
 *            - raiseDispute() creates a REAL dispute on KlerosCore (Court 1, 3 jurors),
 *              emits DisputeRequest, and posts watchdog evidence to EvidenceModule.
 *            - Kleros jurors vote and KlerosCore calls rule(disputeID, ruling):
 *                ruling == 1 -> refund buyer
 *                ruling == 2 (or 0 refuse) -> release to operator
 *         4. Operator may always call operatorRefund(orderId) to voluntarily refund buyer.
 */
contract ProxyEscrow is IArbitrableV2 {
    IArbitratorV2 public constant klerosCore =
        IArbitratorV2(0xE8442307d36e9bf6aB27F1A009F95CE8E11C3479);

    IDisputeTemplateRegistry public constant templateRegistry =
        IDisputeTemplateRegistry(0xe763d31Cb096B4bc7294012B78FC7F148324ebcb);

    IEvidenceModule public constant evidenceModule =
        IEvidenceModule(0xA88A9a25cE7f1d8b3941dA3b322Ba91D009E1397);

    uint256 public constant DISPUTE_WINDOW = 24 hours;
    uint256 public constant RULING_OPTIONS = 2;
    uint256 public constant RULING_REFUND_BUYER = 1;
    uint256 public constant RULING_RELEASE_OPERATOR = 2;

    string internal constant TEMPLATE_DATA =
        '{"title":"Censorship-Resistant VPN Escrow Dispute","description":"A dispute was raised on an escrowed VPN subscription order.\\n\\n**Order ID**: {{orderId}}\\n\\n**Buyer**: {{buyer}}\\n\\n**Operator**: {{operator}}\\n\\n**Plan ID**: {{planId}}\\n\\n**Escrowed Amount (wei)**: {{amount}}\\n\\n**Summary & Automated Watchdog Evidence**: {{evidenceSummary}}","question":"Should the escrowed payment be refunded to the VPN buyer or released to the VPN operator?","answers":[{"id":"0x1","title":"Refund Buyer","description":"VPN access was not delivered, was unreachable, or failed to match the promised plan. Refund the escrowed ETH to the buyer."},{"id":"0x2","title":"Release to Operator","description":"VPN access was delivered and functional (or the buyer did not substantiate a service failure). Release the escrowed ETH to the operator."}],"aliases":{"Buyer":"{{buyer}}","Operator":"{{operator}}"},"policyURI":"/ipfs/QmUXtVE2gGzWtYYhM68XTQMcDDfYFXkgTgeeVUXDbQwUnA","arbitratorChainID":"421614","arbitratorAddress":"0xE8442307d36e9bf6aB27F1A009F95CE8E11C3479","version":"1.0"}';

    string internal constant TEMPLATE_DATA_MAPPINGS =
        '[{"type":"abi/call","abi":"function getCaseData(uint256 _disputeID) view returns ((uint256 orderId, address buyer, address operator, uint256 amount, uint8 planId, string evidenceSummary) data)","address":"{{arbitrableAddress}}","functionName":"getCaseData","args":["{{disputeID}}"],"seek":["orderId","buyer","operator","amount","planId","evidenceSummary"],"populate":["orderId","buyer","operator","amount","planId","evidenceSummary"]}]';

    uint256 public immutable templateId;
    bytes public arbitratorExtraData;

    enum OrderStatus {
        None,
        Funded,
        Disputed,
        Released,
        Refunded
    }

    struct Order {
        uint256 id;
        address buyer;
        address operator;
        uint256 amount;
        uint8 planId;
        uint256 telegramChatId;
        OrderStatus status;
        string evidenceURI;
        uint256 createdAt;
        uint256 disputeDeadline;
        uint256 klerosDisputeId;
        uint256 klerosRuling;
    }

    struct CaseData {
        uint256 orderId;
        address buyer;
        address operator;
        uint256 amount;
        uint8 planId;
        string evidenceSummary;
    }

    uint256 public nextOrderId = 1;
    mapping(uint256 => Order) public orders;
    mapping(uint256 => uint256) public disputeToOrder;
    mapping(address => uint256) public pendingWithdrawals;

    event OrderCreated(
        uint256 indexed orderId,
        address indexed buyer,
        uint256 amount,
        uint8 planId,
        uint256 telegramChatId
    );

    event DisputeRaised(
        uint256 indexed orderId,
        uint256 indexed klerosDisputeId,
        string evidenceURI,
        address klerosCoreArbitrumSepolia
    );

    event OrderSettled(
        uint256 indexed orderId,
        uint8 finalStatus
    );

    constructor() {
        // Kleros V2 General Court (ID 1), 3 jurors, Dispute Kit Classic (ID 1)
        arbitratorExtraData = abi.encode(uint96(1), uint256(3), uint256(1));
        templateId = templateRegistry.setDisputeTemplate(
            "MyanmarVPNEscrow",
            TEMPLATE_DATA,
            TEMPLATE_DATA_MAPPINGS
        );
    }

    function createOrder(
        address operator,
        uint8 planId
    ) external payable returns (uint256) {
        return _createOrder(operator, planId, 0);
    }

    function createOrderForTelegram(
        address operator,
        uint8 planId,
        uint256 telegramChatId
    ) external payable returns (uint256) {
        return _createOrder(operator, planId, telegramChatId);
    }

    function _createOrder(
        address operator,
        uint8 planId,
        uint256 telegramChatId
    ) internal returns (uint256 orderId) {
        require(operator != address(0), "Invalid operator");
        require(planId >= 1 && planId <= 9, "Invalid planId");
        require(msg.value > 0, "Payment must be > 0");

        orderId = nextOrderId++;
        orders[orderId] = Order({
            id: orderId,
            buyer: msg.sender,
            operator: operator,
            amount: msg.value,
            planId: planId,
            telegramChatId: telegramChatId,
            status: OrderStatus.Funded,
            evidenceURI: "",
            createdAt: block.timestamp,
            disputeDeadline: block.timestamp + DISPUTE_WINDOW,
            klerosDisputeId: 0,
            klerosRuling: 0
        });

        emit OrderCreated(
            orderId,
            msg.sender,
            msg.value,
            planId,
            telegramChatId
        );
    }

    function arbitrationCost() external view returns (uint256) {
        return klerosCore.arbitrationCost(arbitratorExtraData);
    }

    /// @notice Buyer confirms VPN access works and releases ETH immediately ($0 Kleros fee).
    function buyerConfirm(uint256 orderId) external {
        Order storage order = orders[orderId];
        require(order.status == OrderStatus.Funded, "Order not funded");
        require(msg.sender == order.buyer, "Only buyer");

        order.status = OrderStatus.Released;
        emit OrderSettled(orderId, uint8(OrderStatus.Released));
        _safePayout(order.operator, order.amount);
    }

    /// @notice Releases funds to operator after the 24h challenge window expires without dispute.
    function claimAfterTimeout(uint256 orderId) external {
        Order storage order = orders[orderId];
        require(order.status == OrderStatus.Funded, "Order not funded");
        require(block.timestamp >= order.disputeDeadline, "Challenge window active");

        order.status = OrderStatus.Released;
        emit OrderSettled(orderId, uint8(OrderStatus.Released));
        _safePayout(order.operator, order.amount);
    }

    /// @notice Operator voluntarily refunds the buyer (allowed whether funded or disputed).
    function operatorRefund(uint256 orderId) external {
        Order storage order = orders[orderId];
        require(msg.sender == order.operator, "Only operator");
        require(
            order.status == OrderStatus.Funded ||
                order.status == OrderStatus.Disputed,
            "Order already settled"
        );

        order.status = OrderStatus.Refunded;
        emit OrderSettled(orderId, uint8(OrderStatus.Refunded));
        _safePayout(order.buyer, order.amount);
    }

    /// @notice Opens a real dispute on Kleros V2 KlerosCore and posts initial watchdog evidence.
    function raiseDispute(
        uint256 orderId,
        string calldata evidenceSummary,
        string calldata evidenceJson
    ) external payable returns (uint256 disputeID) {
        Order storage order = orders[orderId];
        require(order.status == OrderStatus.Funded, "Order not funded");
        require(block.timestamp < order.disputeDeadline, "Dispute window closed");
        require(
            msg.sender == order.buyer || msg.sender == order.operator,
            "Not authorized"
        );

        uint256 cost = klerosCore.arbitrationCost(arbitratorExtraData);
        require(msg.value >= cost, "Insufficient arbitration fee");

        order.status = OrderStatus.Disputed;
        order.evidenceURI = evidenceSummary;

        disputeID = klerosCore.createDispute{value: cost}(
            RULING_OPTIONS,
            arbitratorExtraData
        );

        order.klerosDisputeId = disputeID;
        disputeToOrder[disputeID] = orderId;

        emit DisputeRequest(klerosCore, disputeID, disputeID, templateId, "");
        emit DisputeRaised(orderId, disputeID, evidenceSummary, address(klerosCore));

        if (bytes(evidenceJson).length > 0) {
            evidenceModule.submitEvidence(disputeID, evidenceJson);
        }

        if (msg.value > cost) {
            (bool ok, ) = payable(msg.sender).call{value: msg.value - cost}("");
            require(ok, "Fee refund failed");
        }
    }

    /// @notice KlerosCore callback executing the jury's binding ruling.
    ///         Never reverts past the caller check so KlerosCore can always finalize.
    function rule(uint256 _disputeID, uint256 _ruling) external override {
        require(msg.sender == address(klerosCore), "Only KlerosCore");

        uint256 orderId = disputeToOrder[_disputeID];
        Order storage order = orders[orderId];

        if (order.status != OrderStatus.Disputed) {
            emit Ruling(klerosCore, _disputeID, _ruling);
            return;
        }

        order.klerosRuling = _ruling;
        emit Ruling(klerosCore, _disputeID, _ruling);

        if (_ruling == RULING_REFUND_BUYER) {
            order.status = OrderStatus.Refunded;
            emit OrderSettled(orderId, uint8(OrderStatus.Refunded));
            _safePayout(order.buyer, order.amount);
        } else {
            // Ruling 2 (Release to Operator) or Ruling 0 (Refuse to Arbitrate)
            order.status = OrderStatus.Released;
            emit OrderSettled(orderId, uint8(OrderStatus.Released));
            _safePayout(order.operator, order.amount);
        }
    }

    function _safePayout(address recipient, uint256 amount) internal {
        (bool ok, ) = payable(recipient).call{value: amount}("");
        if (!ok) {
            pendingWithdrawals[recipient] += amount;
        }
    }

    /// @notice Pull fallback if a recipient rejected a direct ETH payout.
    function withdrawPending() external {
        uint256 amount = pendingWithdrawals[msg.sender];
        require(amount > 0, "Nothing pending");
        pendingWithdrawals[msg.sender] = 0;
        (bool ok, ) = payable(msg.sender).call{value: amount}("");
        require(ok, "Withdraw failed");
    }

    function getOrder(uint256 orderId) external view returns (Order memory) {
        return orders[orderId];
    }

    function getCaseData(
        uint256 _disputeID
    ) external view returns (CaseData memory data) {
        Order storage order = orders[disputeToOrder[_disputeID]];
        data = CaseData({
            orderId: order.id,
            buyer: order.buyer,
            operator: order.operator,
            amount: order.amount,
            planId: order.planId,
            evidenceSummary: order.evidenceURI
        });
    }
}

// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {InsurancePool} from "../src/InsurancePool.sol";
import {FlightOracleRegistry} from "../src/FlightOracleRegistry.sol";
import {PolicyManager} from "../src/PolicyManager.sol";

contract RejectEthReceiver {
    receive() external payable {
        revert("no eth");
    }
}

contract InsuranceSystemTest is Test {
    InsurancePool public pool;
    FlightOracleRegistry public registry;
    PolicyManager public manager;

    address public admin = makeAddr("admin");
    address public lp1 = makeAddr("lp1");
    address public lp2 = makeAddr("lp2");
    address public client = makeAddr("client");
    address public oracle1 = makeAddr("oracle1");
    address public oracle2 = makeAddr("oracle2");
    address public oracle3 = makeAddr("oracle3");
    address public outsider = makeAddr("outsider");

    uint256 public quoteSignerKey = 0xA11CE;
    address public quoteSigner;

    bytes32 public constant MODEL_HASH = keccak256("model-v1-logreg");
    string public constant MODEL_VERSION = "v1.0.0";
    string public constant MODEL_CID = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi";
    bytes32 public constant FLIGHT_1 = keccak256("UA101-JFK-LAX-20261201");
    bytes32 public constant INPUT_HASH = keccak256("input-features-hash");

    function setUp() public {
        quoteSigner = vm.addr(quoteSignerKey);
        vm.deal(admin, 20 ether);
        vm.deal(lp1, 20 ether);
        vm.deal(lp2, 20 ether);
        vm.deal(client, 20 ether);
        vm.deal(outsider, 5 ether);

        vm.startPrank(admin);
        pool = new InsurancePool(admin, 8000);
        registry = new FlightOracleRegistry(admin, 2, 3600, 0.005 ether, 0.002 ether);
        manager = new PolicyManager(admin, address(pool), address(registry), quoteSigner, 7200);

        pool.grantRole(pool.POLICY_MANAGER_ROLE(), address(manager));
        registry.grantRole(registry.ORACLE_ROLE(), oracle1);
        registry.grantRole(registry.ORACLE_ROLE(), oracle2);
        registry.grantRole(registry.ORACLE_ROLE(), oracle3);
        registry.registerModel(MODEL_VERSION, MODEL_HASH, MODEL_CID);
        registry.fundSlashPool{value: 0.1 ether}();
        vm.stopPrank();
    }

    function _signQuote(PolicyManager.Quote memory q, uint256 privKey) internal view returns (bytes memory) {
        bytes32 digest = manager.hashQuote(q);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(privKey, digest);
        return abi.encodePacked(r, s, v);
    }

    function _defaultQuote(bytes32 flightId, uint96 payout, uint96 premium)
        internal
        view
        returns (PolicyManager.Quote memory q, bytes memory sig)
    {
        q = PolicyManager.Quote({
            flightId: flightId,
            payout: payout,
            premium: premium,
            deadline: uint64(block.timestamp + 600),
            modelHash: MODEL_HASH
        });
        sig = _signQuote(q, quoteSignerKey);
    }

    function _seedPoolAndBuyPolicy() internal returns (uint256 policyId) {
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();

        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.05 ether);
        vm.prank(client);
        policyId = manager.buyPolicy{value: 0.05 ether}(
            FLIGHT_1,
            0.5 ether,
            uint64(block.timestamp + 10_000),
            q,
            sig
        );
    }

    // --- InsurancePool Unit Tests ---

    function test_DepositAndWithdrawLiquidity() public {
        vm.prank(lp1);
        uint256 shares = pool.depositLiquidity{value: 4 ether}();
        assertEq(shares, 4 ether);
        assertEq(pool.totalAssets(), 4 ether);
        assertEq(pool.availableLiquidity(), 4 ether);

        vm.prank(lp1);
        uint256 out = pool.withdrawLiquidity(2 ether);
        assertEq(out, 2 ether);
        assertEq(pool.totalAssets(), 2 ether);
    }

    function test_DepositProportionalSharesAfterPremium() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();
        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.5 ether);
        vm.prank(client);
        manager.buyPolicy{value: 0.5 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, sig);

        // Pool now has 5.5 ether for 5 ether shares -> 1.1 ether per share
        vm.prank(lp2);
        uint256 shares2 = pool.depositLiquidity{value: 1.1 ether}();
        assertEq(shares2, 1 ether);
    }

    function test_RevertWhen_DirectEthTransferToPool() public {
        vm.prank(lp1);
        (bool ok,) = address(pool).call{value: 1 ether}("");
        assertFalse(ok);
    }

    function test_RevertWhen_ZeroDepositOrWithdraw() public {
        vm.prank(lp1);
        vm.expectRevert(InsurancePool.ZeroAmount.selector);
        pool.depositLiquidity{value: 0}();

        vm.prank(lp1);
        vm.expectRevert(InsurancePool.ZeroAmount.selector);
        pool.withdrawLiquidity(0);
    }

    function test_RevertWhen_WithdrawMoreThanOwnedShares() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 1 ether}();

        vm.prank(lp1);
        vm.expectRevert(abi.encodeWithSelector(InsurancePool.InsufficientShares.selector, 2 ether, 1 ether));
        pool.withdrawLiquidity(2 ether);
    }

    function test_RevertWhen_WithdrawLockedCollateral() public {
        _seedPoolAndBuyPolicy();
        // Total 5.05 ETH, locked 0.5 ETH -> free 4.55 ETH
        vm.prank(lp1);
        vm.expectRevert();
        pool.withdrawLiquidity(5 ether);
    }

    function test_RevertWhen_UtilizationLimitExceeded() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 1 ether}();
        // Max locked = 80% of (1 + 0.05) = 0.84 ETH; try 0.9 ETH payout
        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.9 ether, 0.05 ether);
        vm.prank(client);
        vm.expectRevert();
        manager.buyPolicy{value: 0.05 ether}(FLIGHT_1, 0.9 ether, uint64(block.timestamp + 10_000), q, sig);
    }

    function test_RevertWhen_UnauthorizedPoolCalls() public {
        vm.startPrank(outsider);
        vm.expectRevert();
        pool.lockCollateral(1 ether);
        vm.expectRevert();
        pool.releaseCollateral(1 ether);
        vm.expectRevert();
        pool.creditPayout(outsider, 1 ether);
        vm.expectRevert();
        pool.setMaxUtilizationBps(7000);
        vm.stopPrank();
    }

    function test_UpdateMaxUtilizationAndPausePool() public {
        vm.startPrank(admin);
        pool.setMaxUtilizationBps(7500);
        assertEq(pool.maxUtilizationBps(), 7500);

        pool.pause();
        vm.stopPrank();

        vm.prank(lp1);
        vm.expectRevert();
        pool.depositLiquidity{value: 1 ether}();

        vm.prank(admin);
        pool.unpause();

        vm.prank(lp1);
        pool.depositLiquidity{value: 1 ether}();
        assertEq(pool.totalAssets(), 1 ether);
    }

    function test_RevertWhen_InvalidUtilizationBps() public {
        vm.startPrank(admin);
        vm.expectRevert(abi.encodeWithSelector(InsurancePool.InvalidUtilizationBps.selector, 0));
        pool.setMaxUtilizationBps(0);
        vm.expectRevert(abi.encodeWithSelector(InsurancePool.InvalidUtilizationBps.selector, 9600));
        pool.setMaxUtilizationBps(9600);
        vm.stopPrank();
    }

    function test_RevertWhen_ClaimWithNothingToClaim() public {
        vm.prank(client);
        vm.expectRevert(InsurancePool.NothingToClaim.selector);
        pool.claimPayout();
    }

    // --- FlightOracleRegistry Unit Tests ---

    function test_OracleQuorumAndModelAuditStored() public {
        vm.expectEmit(true, true, false, true);
        emit FlightOracleRegistry.ObservationSubmitted(FLIGHT_1, oracle1, 75, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 75, MODEL_VERSION, INPUT_HASH);

        (bool fin,,) = registry.isFlightFinalized(FLIGHT_1);
        assertFalse(fin);

        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 80, MODEL_VERSION, INPUT_HASH);

        // Still inside challenge window
        (fin,,) = registry.isFlightFinalized(FLIGHT_1);
        assertFalse(fin);

        vm.warp(block.timestamp + 3601);
        bool delayed;
        (fin, delayed,) = registry.isFlightFinalized(FLIGHT_1);
        assertTrue(fin);
        assertTrue(delayed);
    }

    function test_RevertWhen_NonOracleSubmitsObservation() public {
        vm.prank(outsider);
        vm.expectRevert();
        registry.submitObservation(FLIGHT_1, 75, MODEL_VERSION, INPUT_HASH);
    }

    function test_RevertWhen_DuplicateOracleVote() public {
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 75, MODEL_VERSION, INPUT_HASH);

        vm.prank(oracle1);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.DuplicateOracleVote.selector, FLIGHT_1, oracle1));
        registry.submitObservation(FLIGHT_1, 75, MODEL_VERSION, INPUT_HASH);
    }

    function test_RevertWhen_SubmitAfterQuorumReached() public {
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 75, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 75, MODEL_VERSION, INPUT_HASH);

        vm.prank(oracle3);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.QuorumAlreadyReached.selector, FLIGHT_1));
        registry.submitObservation(FLIGHT_1, 75, MODEL_VERSION, INPUT_HASH);
    }

    function test_DisputeChallengerWinsGetsStakeAndBonus() public {
        // Oracles mistakenly report on-time (10 min)
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 15, MODEL_VERSION, INPUT_HASH);

        uint256 balBefore = client.balance;
        vm.prank(client);
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "bafyevidence123");

        (bool fin,, bool disp) = registry.isFlightFinalized(FLIGHT_1);
        assertFalse(fin);
        assertTrue(disp);

        // Arbiter confirms flight was actually delayed
        vm.prank(admin);
        registry.resolveDispute(FLIGHT_1, true);

        bool delayed;
        (fin, delayed,) = registry.isFlightFinalized(FLIGHT_1);
        assertTrue(fin);
        assertTrue(delayed);
        // Client gets back 0.005 stake + 0.002 bonus
        assertEq(client.balance, balBefore + 0.002 ether);
    }

    function test_DisputeChallengerLosesStakeSlashed() public {
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);

        uint256 poolBefore = registry.oracleSlashPool();
        vm.prank(outsider);
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "bafyfake");

        vm.prank(admin);
        registry.resolveDispute(FLIGHT_1, false);

        assertEq(registry.oracleSlashPool(), poolBefore + 0.005 ether);
    }

    function test_RevertWhen_DisputeAfterChallengeWindow() public {
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);

        vm.warp(block.timestamp + 3601);
        vm.prank(client);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.ChallengeWindowClosed.selector, FLIGHT_1));
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "bafylate");
    }

    function test_ReplaceOracleAndPauseRegistry() public {
        address newOracle = makeAddr("newOracle");
        vm.prank(admin);
        registry.replaceOracle(oracle3, newOracle);

        assertFalse(registry.hasRole(registry.ORACLE_ROLE(), oracle3));
        assertTrue(registry.hasRole(registry.ORACLE_ROLE(), newOracle));

        vm.prank(admin);
        registry.pause();

        vm.prank(newOracle);
        vm.expectRevert();
        registry.submitObservation(FLIGHT_1, 70, MODEL_VERSION, INPUT_HASH);

        vm.prank(admin);
        registry.unpause();
    }

    function test_ModelDeactivationBlocksNewPolicy() public {
        vm.prank(admin);
        registry.setModelActive(MODEL_HASH, false);

        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();
        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.05 ether);

        vm.prank(client);
        vm.expectRevert(abi.encodeWithSelector(PolicyManager.ModelNotActive.selector, MODEL_HASH));
        manager.buyPolicy{value: 0.05 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, sig);
    }

    // --- PolicyManager FSM & EIP-712 Integration Tests ---

    function test_FullMainScenario_BuyQuorumSettleClaim() public {
        uint256 policyId = _seedPoolAndBuyPolicy();

        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 90, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 95, MODEL_VERSION, INPUT_HASH);

        vm.warp(block.timestamp + 3601);

        vm.expectEmit(true, false, false, true);
        emit PolicyManager.PolicySettled(policyId, PolicyManager.PolicyState.PaidOut, 0.5 ether);
        manager.settlePolicy(policyId);

        (,,,, PolicyManager.PolicyState st,,) = manager.policies(policyId);
        assertEq(uint8(st), uint8(PolicyManager.PolicyState.PaidOut));

        uint256 balBefore = client.balance;
        vm.prank(client);
        pool.claimPayout();
        assertEq(client.balance, balBefore + 0.5 ether);
    }

    function test_FullScenario_OnTimeExpiresAndReleasesCollateral() public {
        uint256 policyId = _seedPoolAndBuyPolicy();
        assertEq(pool.totalLockedCollateral(), 0.5 ether);

        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 5, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);

        vm.warp(block.timestamp + 3601);
        manager.settlePolicy(policyId);

        (,,,, PolicyManager.PolicyState st,,) = manager.policies(policyId);
        assertEq(uint8(st), uint8(PolicyManager.PolicyState.Expired));
        assertEq(pool.totalLockedCollateral(), 0);
    }

    function test_StateMachine_ActiveToDisputedToPaidOut() public {
        uint256 policyId = _seedPoolAndBuyPolicy();

        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 10, MODEL_VERSION, INPUT_HASH);

        vm.prank(client);
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "bafyproof");

        manager.markDisputed(policyId);
        (,,,, PolicyManager.PolicyState st,,) = manager.policies(policyId);
        assertEq(uint8(st), uint8(PolicyManager.PolicyState.Disputed));

        // Cannot settle while dispute is unresolved
        vm.expectRevert(abi.encodeWithSelector(PolicyManager.FlightNotFinalized.selector, FLIGHT_1));
        manager.settlePolicy(policyId);

        vm.prank(admin);
        registry.resolveDispute(FLIGHT_1, true);

        manager.settlePolicy(policyId);
        (,,,, st,,) = manager.policies(policyId);
        assertEq(uint8(st), uint8(PolicyManager.PolicyState.PaidOut));
    }

    function test_RevertWhen_InvalidStateTransitions() public {
        uint256 policyId = _seedPoolAndBuyPolicy();

        // Active -> Disputed fails if no dispute in registry
        vm.expectRevert(abi.encodeWithSelector(PolicyManager.FlightNotDisputed.selector, FLIGHT_1));
        manager.markDisputed(policyId);

        // Settle to Expired
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 0, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 0, MODEL_VERSION, INPUT_HASH);
        vm.warp(block.timestamp + 3601);
        manager.settlePolicy(policyId);

        // Expired -> PaidOut/Expired (double settle) reverts
        vm.expectRevert(
            abi.encodeWithSelector(PolicyManager.InvalidPolicyState.selector, PolicyManager.PolicyState.Expired)
        );
        manager.settlePolicy(policyId);

        // Expired -> Disputed reverts
        vm.expectRevert(
            abi.encodeWithSelector(PolicyManager.InvalidPolicyState.selector, PolicyManager.PolicyState.Expired)
        );
        manager.markDisputed(policyId);
    }

    function test_RevertWhen_QuoteExpired() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();
        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.05 ether);

        vm.warp(block.timestamp + 601);
        vm.prank(client);
        vm.expectRevert(abi.encodeWithSelector(PolicyManager.QuoteExpired.selector, q.deadline, block.timestamp));
        manager.buyPolicy{value: 0.05 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, sig);
    }

    function test_RevertWhen_InvalidEIP712Signature() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();

        PolicyManager.Quote memory q = PolicyManager.Quote({
            flightId: FLIGHT_1,
            payout: 0.5 ether,
            premium: 0.05 ether,
            deadline: uint64(block.timestamp + 600),
            modelHash: MODEL_HASH
        });
        bytes memory badSig = _signQuote(q, 0xBAD);

        vm.prank(client);
        vm.expectRevert(PolicyManager.InvalidSignature.selector);
        manager.buyPolicy{value: 0.05 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, badSig);
    }

    function test_RevertWhen_QuoteReplayAttempted() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();
        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.05 ether);

        vm.prank(client);
        manager.buyPolicy{value: 0.05 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, sig);

        vm.prank(client);
        vm.expectRevert();
        manager.buyPolicy{value: 0.05 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, sig);
    }

    function test_RevertWhen_DepartureTooSoon() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();
        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.05 ether);

        vm.prank(client);
        vm.expectRevert();
        manager.buyPolicy{value: 0.05 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 100), q, sig);
    }

    function test_RevertWhen_ManagerPausedAndClaimStillWorks() public {
        uint256 policyId = _seedPoolAndBuyPolicy();

        vm.prank(admin);
        manager.pause();

        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.1 ether, 0.01 ether);
        vm.prank(client);
        vm.expectRevert();
        manager.buyPolicy{value: 0.01 ether}(FLIGHT_1, 0.1 ether, uint64(block.timestamp + 10_000), q, sig);

        // Existing policy settlement & claim remain operational during pause
        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 90, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 90, MODEL_VERSION, INPUT_HASH);
        vm.warp(block.timestamp + 3601);
        manager.settlePolicy(policyId);

        vm.prank(client);
        pool.claimPayout();
    }

    function test_SetQuoteSignerRotation() public {
        uint256 newKey = 0xB0B;
        address newSigner = vm.addr(newKey);
        vm.prank(admin);
        manager.setQuoteSigner(newSigner);
        assertEq(manager.quoteSigner(), newSigner);

        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();
        PolicyManager.Quote memory q = PolicyManager.Quote({
            flightId: FLIGHT_1,
            payout: 0.2 ether,
            premium: 0.02 ether,
            deadline: uint64(block.timestamp + 600),
            modelHash: MODEL_HASH
        });
        bytes memory sig = _signQuote(q, newKey);

        vm.prank(client);
        uint256 pid = manager.buyPolicy{value: 0.02 ether}(
            FLIGHT_1, 0.2 ether, uint64(block.timestamp + 10_000), q, sig
        );
        assertEq(pid, 0);
    }

    function test_PaginationGetPolicies() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 10 ether}();

        for (uint256 i = 0; i < 3; i++) {
            bytes32 fid = keccak256(abi.encodePacked("FLIGHT-", i));
            (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(fid, 0.2 ether, 0.02 ether);
            vm.prank(client);
            manager.buyPolicy{value: 0.02 ether}(fid, 0.2 ether, uint64(block.timestamp + 10_000), q, sig);
        }

        PolicyManager.Policy[] memory page = manager.getPolicies(1, 2);
        assertEq(page.length, 2);
        assertEq(page[0].flightId, keccak256(abi.encodePacked("FLIGHT-", uint256(1))));
        assertEq(manager.getPolicies(10, 5).length, 0);
    }

    function test_PullPaymentProtectsAgainstRejectingReceiver() public {
        RejectEthReceiver badClient = new RejectEthReceiver();
        vm.deal(address(badClient), 1 ether);
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();

        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.05 ether);
        vm.prank(address(badClient));
        uint256 pid = manager.buyPolicy{value: 0.05 ether}(
            FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, sig
        );

        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 90, MODEL_VERSION, INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 90, MODEL_VERSION, INPUT_HASH);
        vm.warp(block.timestamp + 3601);

        // Settlement still succeeds even though badClient rejects direct ETH
        manager.settlePolicy(pid);
        assertEq(pool.pendingPayouts(address(badClient)), 0.5 ether);

        vm.prank(address(badClient));
        vm.expectRevert(InsurancePool.TransferFailed.selector);
        pool.claimPayout();
    }

    function test_RevertWhen_PolicyNotFound() public {
        vm.expectRevert(abi.encodeWithSelector(PolicyManager.PolicyNotFound.selector, 99));
        manager.settlePolicy(99);
    }

    function test_RevertWhen_InvalidQuoteParams() public {
        vm.prank(lp1);
        pool.depositLiquidity{value: 5 ether}();
        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, 0.5 ether, 0.05 ether);

        vm.prank(client);
        vm.expectRevert(PolicyManager.InvalidQuoteParameters.selector);
        manager.buyPolicy{value: 0.01 ether}(FLIGHT_1, 0.5 ether, uint64(block.timestamp + 10_000), q, sig);
    }

    function test_Fuzz_DepositAndBuyWithinUtilization(uint96 depositAmt, uint96 payoutAmt) public {
        uint256 dep = bound(uint256(depositAmt), 1 ether, 20 ether);
        uint256 maxPay = (dep * 8000) / 10_000;
        uint96 pay = uint96(bound(uint256(payoutAmt), 0.01 ether, maxPay));
        uint96 prem = uint96(pay / 10);

        vm.deal(lp1, dep);
        vm.prank(lp1);
        pool.depositLiquidity{value: dep}();

        (PolicyManager.Quote memory q, bytes memory sig) = _defaultQuote(FLIGHT_1, pay, prem);
        vm.deal(client, prem);
        vm.prank(client);
        uint256 pid = manager.buyPolicy{value: prem}(FLIGHT_1, pay, uint64(block.timestamp + 10_000), q, sig);
        assertEq(pid, 0);
        assertEq(pool.totalLockedCollateral(), pay);
    }
}

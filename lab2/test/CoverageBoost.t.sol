// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {InsurancePool} from "../src/InsurancePool.sol";
import {FlightOracleRegistry} from "../src/FlightOracleRegistry.sol";
import {PolicyManager} from "../src/PolicyManager.sol";

contract CoverageBoostTest is Test {
    InsurancePool public pool;
    FlightOracleRegistry public registry;
    PolicyManager public manager;

    address public admin = makeAddr("admin");
    address public oracle1 = makeAddr("oracle1");
    address public oracle2 = makeAddr("oracle2");
    address public client = makeAddr("client");

    uint256 public quoteSignerKey = 0xA11CE;
    bytes32 public constant MODEL_HASH = keccak256("model-v1");
    bytes32 public constant FLIGHT_1 = keccak256("FL-BOOST-1");
    bytes32 public constant INPUT_HASH = keccak256("input-1");

    function setUp() public {
        vm.deal(admin, 20 ether);
        vm.deal(client, 20 ether);
        vm.startPrank(admin);
        pool = new InsurancePool(admin, 8000);
        registry = new FlightOracleRegistry(admin, 2, 3600, 0.005 ether, 0.002 ether);
        manager = new PolicyManager(admin, address(pool), address(registry), vm.addr(quoteSignerKey), 7200);

        pool.grantRole(pool.POLICY_MANAGER_ROLE(), address(manager));
        registry.grantRole(registry.ORACLE_ROLE(), oracle1);
        registry.grantRole(registry.ORACLE_ROLE(), oracle2);
        registry.registerModel("v1", MODEL_HASH, "bafycid");
        vm.stopPrank();
    }

    function test_ConstructorValidations() public {
        vm.expectRevert(abi.encodeWithSelector(InsurancePool.InvalidUtilizationBps.selector, 0));
        new InsurancePool(admin, 0);
        vm.expectRevert(abi.encodeWithSelector(InsurancePool.InvalidUtilizationBps.selector, 9999));
        new InsurancePool(admin, 9999);

        vm.expectRevert(FlightOracleRegistry.ZeroAddress.selector);
        new FlightOracleRegistry(address(0), 2, 3600, 1, 1);
        vm.expectRevert(FlightOracleRegistry.InvalidQuorum.selector, 0);
        new FlightOracleRegistry(admin, 0, 3600, 1, 1);

        vm.expectRevert(PolicyManager.ZeroAddress.selector);
        new PolicyManager(address(0), address(pool), address(registry), admin, 100);
        vm.expectRevert(PolicyManager.ZeroAddress.selector);
        new PolicyManager(admin, address(0), address(registry), admin, 100);
        vm.expectRevert(PolicyManager.ZeroAddress.selector);
        new PolicyManager(admin, address(pool), address(0), admin, 100);
        vm.expectRevert(PolicyManager.ZeroAddress.selector);
        new PolicyManager(admin, address(pool), address(registry), address(0), 100);
    }

    function test_RegistryEdgeAndAdminBranches() public {
        vm.expectRevert();
        registry.fundSlashPool{value: 0}();

        vm.startPrank(admin);
        vm.expectRevert(FlightOracleRegistry.ZeroHash.selector);
        registry.registerModel("v2", bytes32(0), "cid");
        vm.expectRevert(FlightOracleRegistry.EmptyString.selector);
        registry.registerModel("", keccak256("m2"), "cid");
        vm.expectRevert(FlightOracleRegistry.EmptyString.selector);
        registry.registerModel("v2", keccak256("m2"), "");
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.ModelAlreadyRegistered.selector, MODEL_HASH));
        registry.registerModel("v1", MODEL_HASH, "bafycid");
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.ModelNotFound.selector, keccak256("unknown")));
        registry.setModelActive(keccak256("unknown"), false);

        vm.expectRevert(FlightOracleRegistry.ZeroAddress.selector);
        registry.replaceOracle(address(0), oracle2);
        vm.expectRevert(FlightOracleRegistry.ZeroAddress.selector);
        registry.replaceOracle(oracle1, address(0));

        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.InvalidQuorum.selector, 0));
        registry.setQuorum(0);
        registry.setQuorum(3);
        assertEq(registry.quorum(), 3);
        registry.setQuorum(2);

        registry.setChallengeWindow(1800);
        assertEq(registry.challengeWindow(), 1800);
        vm.stopPrank();
    }

    function test_OracleAndDisputeNegativeBranches() public {
        (bool fin,,) = registry.isFlightFinalized(FLIGHT_1);
        assertFalse(fin);

        vm.startPrank(oracle1);
        vm.expectRevert(FlightOracleRegistry.ZeroHash.selector);
        registry.submitObservation(bytes32(0), 70, "v1", INPUT_HASH);
        vm.expectRevert(FlightOracleRegistry.ZeroHash.selector);
        registry.submitObservation(FLIGHT_1, 70, "v1", bytes32(0));
        vm.expectRevert(FlightOracleRegistry.EmptyString.selector);
        registry.submitObservation(FLIGHT_1, 70, "", INPUT_HASH);
        vm.stopPrank();

        vm.prank(client);
        vm.expectRevert(FlightOracleRegistry.EmptyString.selector);
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "");

        vm.prank(client);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.QuorumNotReached.selector, FLIGHT_1));
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "bafy");

        vm.prank(admin);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.NoActiveDispute.selector, FLIGHT_1));
        registry.resolveDispute(FLIGHT_1, true);

        vm.prank(oracle1);
        registry.submitObservation(FLIGHT_1, 10, "v1", INPUT_HASH);
        vm.prank(oracle2);
        registry.submitObservation(FLIGHT_1, 10, "v1", INPUT_HASH);

        vm.prank(client);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.InsufficientDisputeStake.selector, 0.005 ether, 1));
        registry.openDispute{value: 1}(FLIGHT_1, "bafy");

        vm.prank(client);
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "bafy");

        vm.prank(client);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.DisputeAlreadyOpened.selector, FLIGHT_1));
        registry.openDispute{value: 0.005 ether}(FLIGHT_1, "bafy2");

        // Resolve when oracleSlashPool == 0 (bonus = 0 branch)
        vm.prank(admin);
        registry.resolveDispute(FLIGHT_1, true);

        // Double resolve reverts
        vm.prank(admin);
        vm.expectRevert(abi.encodeWithSelector(FlightOracleRegistry.NoActiveDispute.selector, FLIGHT_1));
        registry.resolveDispute(FLIGHT_1, true);
    }

    function test_PoolAndManagerEdgeBranches() public {
        vm.startPrank(address(manager));
        vm.expectRevert(InsurancePool.ZeroAmount.selector);
        pool.receivePremium{value: 0}();
        vm.expectRevert(InsurancePool.ZeroAmount.selector);
        pool.lockCollateral(0);
        vm.expectRevert(InsurancePool.ZeroAmount.selector);
        pool.releaseCollateral(0);
        vm.expectRevert(abi.encodeWithSelector(InsurancePool.InsufficientLockedCollateral.selector, 1, 0));
        pool.releaseCollateral(1);
        vm.expectRevert(InsurancePool.ZeroAmount.selector);
        pool.creditPayout(client, 0);
        vm.expectRevert(abi.encodeWithSelector(InsurancePool.InsufficientLockedCollateral.selector, 1, 0));
        pool.creditPayout(client, 1);
        vm.stopPrank();

        // Withdraw blocked by utilization cap even if raw free > amount
        vm.prank(client);
        pool.depositLiquidity{value: 10 ether}();
        vm.prank(address(manager));
        pool.lockCollateral(7.5 ether); // 75% utilization
        vm.prank(client);
        vm.expectRevert(); // withdrawing 1 ether would push utilization to 7.5/9 = 83.3% > 80%
        pool.withdrawLiquidity(1 ether);

        // PolicyManager edge branches
        vm.startPrank(admin);
        vm.expectRevert(PolicyManager.ZeroAddress.selector);
        manager.setQuoteSigner(address(0));
        vm.stopPrank();

        vm.expectRevert(abi.encodeWithSelector(PolicyManager.PolicyNotFound.selector, 0));
        manager.markDisputed(0);

        PolicyManager.Quote memory q = PolicyManager.Quote({
            flightId: FLIGHT_1,
            payout: 0.1 ether,
            premium: 0.01 ether,
            deadline: uint64(block.timestamp + 600),
            modelHash: MODEL_HASH
        });
        bytes32 digest = manager.hashQuote(q);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(quoteSignerKey, digest);
        bytes memory sig = abi.encodePacked(r, s, v);

        vm.startPrank(client);
        vm.expectRevert(PolicyManager.ZeroAmount.selector);
        manager.buyPolicy{value: 0.01 ether}(FLIGHT_1, 0, uint64(block.timestamp + 10_000), q, sig);

        vm.expectRevert(PolicyManager.InvalidQuoteParameters.selector);
        manager.buyPolicy{value: 0.01 ether}(keccak256("other"), 0.1 ether, uint64(block.timestamp + 10_000), q, sig);
        vm.stopPrank();
    }
}

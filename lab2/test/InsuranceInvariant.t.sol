// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {InsurancePool} from "../src/InsurancePool.sol";
import {FlightOracleRegistry} from "../src/FlightOracleRegistry.sol";
import {PolicyManager} from "../src/PolicyManager.sol";

contract InsuranceHandler is Test {
    InsurancePool public pool;
    FlightOracleRegistry public registry;
    PolicyManager public manager;

    uint256 public quoteSignerKey = 0xA11CE;
    bytes32 public modelHash = keccak256("model-v1");
    address[] public actors;
    uint256 public nonce;

    constructor(InsurancePool _pool, FlightOracleRegistry _registry, PolicyManager _manager) {
        pool = _pool;
        registry = _registry;
        manager = _manager;
        actors.push(makeAddr("actor0"));
        actors.push(makeAddr("actor1"));
        actors.push(makeAddr("actor2"));
        for (uint256 i = 0; i < actors.length; i++) {
            vm.deal(actors[i], 100 ether);
        }
    }

    function actorCount() external view returns (uint256) {
        return actors.length;
    }

    function actorAt(uint256 i) external view returns (address) {
        return actors[i];
    }

    function deposit(uint256 actorIdx, uint96 rawAmount) external {
        address actor = actors[actorIdx % actors.length];
        uint256 amount = bound(uint256(rawAmount), 0.1 ether, 5 ether);
        vm.deal(actor, amount);
        vm.prank(actor);
        try pool.depositLiquidity{value: amount}() {} catch {}
    }

    function withdraw(uint256 actorIdx, uint256 shareFraction) external {
        address actor = actors[actorIdx % actors.length];
        uint256 shares = pool.lpShares(actor);
        if (shares == 0) return;
        uint256 burn = bound(shareFraction, 1, shares);
        vm.prank(actor);
        try pool.withdrawLiquidity(burn) {} catch {}
    }

    function buyPolicy(uint256 actorIdx, uint96 rawPayout) external {
        address actor = actors[actorIdx % actors.length];
        uint256 free = pool.availableLiquidity();
        if (free < 0.05 ether) return;
        uint96 payout = uint96(bound(uint256(rawPayout), 0.01 ether, 0.5 ether));
        uint96 premium = uint96(payout / 10);
        bytes32 fid = keccak256(abi.encodePacked("INV-FLIGHT-", nonce++));

        PolicyManager.Quote memory q = PolicyManager.Quote({
            flightId: fid,
            payout: payout,
            premium: premium,
            deadline: uint64(block.timestamp + 600),
            modelHash: modelHash
        });
        bytes32 digest = manager.hashQuote(q);
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(quoteSignerKey, digest);
        bytes memory sig = abi.encodePacked(r, s, v);

        vm.deal(actor, premium);
        vm.prank(actor);
        try manager.buyPolicy{value: premium}(fid, payout, uint64(block.timestamp + 10_000), q, sig) {} catch {}
    }

    function claim(uint256 actorIdx) external {
        address actor = actors[actorIdx % actors.length];
        vm.prank(actor);
        try pool.claimPayout() {} catch {}
    }
}

contract InsuranceInvariantTest is Test {
    InsurancePool public pool;
    FlightOracleRegistry public registry;
    PolicyManager public manager;
    InsuranceHandler public handler;

    address public admin = makeAddr("admin");

    function setUp() public {
        address signer = vm.addr(0xA11CE);
        vm.startPrank(admin);
        pool = new InsurancePool(admin, 8000);
        registry = new FlightOracleRegistry(admin, 2, 3600, 0.005 ether, 0.002 ether);
        manager = new PolicyManager(admin, address(pool), address(registry), signer, 7200);
        pool.grantRole(pool.POLICY_MANAGER_ROLE(), address(manager));
        registry.registerModel("v1", keccak256("model-v1"), "bafycid");
        vm.stopPrank();

        handler = new InsuranceHandler(pool, registry, manager);
        targetContract(address(handler));
    }

    /// @notice Pool ETH balance must always cover totalAssets + pending payouts.
    function invariant_PoolBalanceCoversAssetsAndPending() public view {
        assertEq(address(pool).balance, pool.totalAssets() + pool.totalPendingPayouts());
    }

    /// @notice Locked collateral must never exceed maxUtilizationBps of totalAssets.
    function invariant_LockedCollateralRespectsUtilizationCap() public view {
        uint256 maxAllowed = (pool.totalAssets() * pool.maxUtilizationBps()) / pool.BPS_DENOMINATOR();
        assertLe(pool.totalLockedCollateral(), maxAllowed);
    }

    /// @notice Sum of all actor LP shares must equal totalShares.
    function invariant_SumOfLpSharesEqualsTotalShares() public view {
        uint256 sumShares;
        for (uint256 i = 0; i < handler.actorCount(); i++) {
            sumShares += pool.lpShares(handler.actorAt(i));
        }
        assertEq(sumShares, pool.totalShares());
    }

    /// @notice Max utilization ratio can never exceed hard cap (95%).
    function invariant_MaxUtilizationBounded() public view {
        assertLe(pool.maxUtilizationBps(), pool.MAX_ALLOWED_UTILIZATION_BPS());
    }
}

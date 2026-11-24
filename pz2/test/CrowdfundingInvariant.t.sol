// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {StdInvariant} from "forge-std/StdInvariant.sol";
import {RewardToken} from "../src/RewardToken.sol";
import {CreatorRegistry} from "../src/CreatorRegistry.sol";
import {CrowdfundingPlatform} from "../src/CrowdfundingPlatform.sol";

/// @title CrowdfundingHandler
/// @notice Bounded actor handler for Foundry stateful invariant testing.
contract CrowdfundingHandler is Test {
    CreatorRegistry public registry;
    CrowdfundingPlatform public platform;
    address public creator = makeAddr("invCreator");
    address[] public backers;

    constructor(CreatorRegistry _registry, CrowdfundingPlatform _platform) {
        registry = _registry;
        platform = _platform;
        backers.push(makeAddr("b0"));
        backers.push(makeAddr("b1"));
        backers.push(makeAddr("b2"));
    }

    function createCampaign(uint96 goal, uint64 duration) external {
        goal = uint96(bound(goal, 0.1 ether, 10 ether));
        duration = uint64(bound(duration, 60, 7 days));
        vm.prank(creator);
        platform.createCampaign("Invariant Campaign", goal, duration);
    }

    function contribute(uint256 idSeed, uint256 backerSeed, uint96 amount) external {
        uint256 count = platform.campaignCount();
        if (count == 0) return;
        uint256 id = idSeed % count;
        address backer = backers[backerSeed % backers.length];
        amount = uint96(bound(amount, 1, 2 ether));

        CrowdfundingPlatform.CampaignView memory c = platform.getCampaign(id);
        if (c.cancelled || block.timestamp >= c.deadline) return;

        vm.deal(backer, amount);
        vm.prank(backer);
        platform.contribute{value: amount}(id);
    }

    function warpTime(uint64 delta) external {
        delta = uint64(bound(delta, 1, 2 days));
        vm.warp(block.timestamp + delta);
    }

    function claimCreator(uint256 idSeed) external {
        uint256 count = platform.campaignCount();
        if (count == 0) return;
        uint256 id = idSeed % count;
        CrowdfundingPlatform.CampaignView memory c = platform.getCampaign(id);
        if (c.cancelled || c.withdrawn || block.timestamp < c.deadline || c.raised < c.goal) return;

        vm.prank(c.creator);
        platform.claimCreatorFunds(id);
    }

    function claimRefund(uint256 idSeed, uint256 backerSeed) external {
        uint256 count = platform.campaignCount();
        if (count == 0) return;
        uint256 id = idSeed % count;
        address backer = backers[backerSeed % backers.length];
        CrowdfundingPlatform.CampaignView memory c = platform.getCampaign(id);
        bool failed = block.timestamp >= c.deadline && c.raised < c.goal;
        if (!c.cancelled && !failed) return;
        if (platform.contributions(id, backer) == 0) return;

        vm.prank(backer);
        platform.claimRefund(id);
    }
}

contract CrowdfundingInvariantTest is StdInvariant, Test {
    RewardToken internal token;
    CreatorRegistry internal registry;
    CrowdfundingPlatform internal platform;
    CrowdfundingHandler internal handler;

    address internal admin = makeAddr("admin");

    function setUp() public {
        vm.startPrank(admin);
        token = new RewardToken(admin);
        registry = new CreatorRegistry(admin);
        platform = new CrowdfundingPlatform(admin, address(registry), address(token), 250, 100);
        token.grantRole(token.MINTER_ROLE(), address(platform));
        registry.grantRole(registry.PLATFORM_ROLE(), address(platform));
        vm.stopPrank();

        handler = new CrowdfundingHandler(registry, platform);

        address invCreator = handler.creator();
        vm.prank(invCreator);
        registry.applyAsCreator("InvCreator", "ipfs://inv");
        vm.prank(admin);
        registry.verifyCreator(invCreator);

        targetContract(address(handler));
    }

    /// @notice Contract ETH balance must always equal totalLockedEth across all campaigns & fees.
    function invariant_contractBalanceMatchesTotalLockedEth() public view {
        assertEq(address(platform).balance, platform.totalLockedEth());
    }

    /// @notice Platform fee must never exceed 10% (MAX_FEE_BPS).
    function invariant_feeWithinMaxCap() public view {
        assertLe(platform.platformFeeBps(), platform.MAX_FEE_BPS());
    }
}

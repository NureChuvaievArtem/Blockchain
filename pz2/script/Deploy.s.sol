// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console2} from "forge-std/Script.sol";
import {RewardToken} from "../src/RewardToken.sol";
import {CreatorRegistry} from "../src/CreatorRegistry.sol";
import {CrowdfundingPlatform} from "../src/CrowdfundingPlatform.sol";

/// @title DeployCrowdfunding
/// @notice Parameterized deployment script for RewardToken, CreatorRegistry, and CrowdfundingPlatform.
contract DeployCrowdfunding is Script {
    function run() external returns (RewardToken token, CreatorRegistry registry, CrowdfundingPlatform platform) {
        uint256 deployerKey = vm.envOr(
            "PRIVATE_KEY",
            uint256(0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80)
        );
        uint16 feeBps = uint16(vm.envOr("PLATFORM_FEE_BPS", uint256(250)));
        uint256 rewardRate = vm.envOr("REWARD_RATE", uint256(100));
        address admin = vm.addr(deployerKey);

        vm.startBroadcast(deployerKey);

        token = new RewardToken(admin);
        registry = new CreatorRegistry(admin);
        platform = new CrowdfundingPlatform(
            admin,
            address(registry),
            address(token),
            feeBps,
            rewardRate
        );

        token.grantRole(token.MINTER_ROLE(), address(platform));
        registry.grantRole(registry.PLATFORM_ROLE(), address(platform));

        vm.stopBroadcast();

        console2.log("Admin:               ", admin);
        console2.log("RewardToken:         ", address(token));
        console2.log("CreatorRegistry:     ", address(registry));
        console2.log("CrowdfundingPlatform:", address(platform));
    }
}

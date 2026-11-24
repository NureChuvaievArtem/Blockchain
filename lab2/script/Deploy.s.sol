// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console2} from "forge-std/Script.sol";
import {InsurancePool} from "../src/InsurancePool.sol";
import {FlightOracleRegistry} from "../src/FlightOracleRegistry.sol";
import {PolicyManager} from "../src/PolicyManager.sol";

/// @title DeployInsuranceSystem
/// @notice Deploys InsurancePool, FlightOracleRegistry, and PolicyManager and wires roles.
contract DeployInsuranceSystem is Script {
    function run()
        external
        returns (InsurancePool pool, FlightOracleRegistry registry, PolicyManager manager)
    {
        uint256 deployerKey = vm.envOr(
            "PRIVATE_KEY",
            uint256(0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80)
        );
        address admin = vm.addr(deployerKey);
        address quoteSigner = vm.envOr("QUOTE_SIGNER", admin);

        uint16 maxUtilBps = uint16(vm.envOr("MAX_UTIL_BPS", uint256(8000)));
        uint8 quorum = uint8(vm.envOr("ORACLE_QUORUM", uint256(2)));
        uint64 challengeWindow = uint64(vm.envOr("CHALLENGE_WINDOW", uint256(3600)));
        uint96 disputeStake = uint96(vm.envOr("DISPUTE_STAKE_WEI", uint256(0.005 ether)));
        uint96 disputeBonus = uint96(vm.envOr("DISPUTE_BONUS_WEI", uint256(0.002 ether)));
        uint64 minLeadTime = uint64(vm.envOr("MIN_LEAD_TIME", uint256(7200)));

        vm.startBroadcast(deployerKey);

        pool = new InsurancePool(admin, maxUtilBps);
        registry = new FlightOracleRegistry(admin, quorum, challengeWindow, disputeStake, disputeBonus);
        manager = new PolicyManager(admin, address(pool), address(registry), quoteSigner, minLeadTime);

        pool.grantRole(pool.POLICY_MANAGER_ROLE(), address(manager));
        registry.grantRole(registry.ORACLE_ROLE(), admin);

        vm.stopBroadcast();

        console2.log("Admin:               ", admin);
        console2.log("QuoteSigner:         ", quoteSigner);
        console2.log("InsurancePool:       ", address(pool));
        console2.log("FlightOracleRegistry:", address(registry));
        console2.log("PolicyManager:       ", address(manager));
    }
}

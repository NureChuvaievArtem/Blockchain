// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {Script, console2} from "forge-std/Script.sol";
import {InsurancePool} from "../src/InsurancePool.sol";
import {FlightOracleRegistry} from "../src/FlightOracleRegistry.sol";
import {PolicyManager} from "../src/PolicyManager.sol";

/// @title SeedAndScenario
/// @notice Seeds demo data (LP deposit, model registration, slash pool) and runs the main policy lifecycle.
contract SeedAndScenario is Script {
    function run() external {
        uint256 deployerKey = vm.envOr(
            "PRIVATE_KEY",
            uint256(0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80)
        );
        address admin = vm.addr(deployerKey);

        InsurancePool pool = InsurancePool(payable(vm.envAddress("INSURANCE_POOL_ADDRESS")));
        FlightOracleRegistry registry = FlightOracleRegistry(vm.envAddress("ORACLE_REGISTRY_ADDRESS"));
        PolicyManager manager = PolicyManager(vm.envAddress("POLICY_MANAGER_ADDRESS"));

        bytes32 modelHash = keccak256("nycflights13-logreg-v1.0.0");
        bytes32 flightId = keccak256(abi.encodePacked("UA101-JFK-LAX-", block.timestamp));
        bytes32 inputHash = keccak256("origin=JFK,carrier=UA,hour=19,month=12");

        vm.startBroadcast(deployerKey);

        // 1. Seed LP liquidity & oracle slash pool
        pool.depositLiquidity{value: 0.002 ether}();
        registry.fundSlashPool{value: 0.0005 ether}();
        if (!registry.isModelActive(modelHash)) {
            registry.registerModel("v1.0.0", modelHash, "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi");
        }

        // 2. Sign EIP-712 quote & buy policy
        PolicyManager.Quote memory q = PolicyManager.Quote({
            flightId: flightId,
            payout: 0.001 ether,
            premium: 0.0001 ether,
            deadline: uint64(block.timestamp + 600),
            modelHash: modelHash
        });
        (uint8 v, bytes32 r, bytes32 s) = vm.sign(deployerKey, manager.hashQuote(q));
        bytes memory sig = abi.encodePacked(r, s, v);

        uint256 policyId = manager.buyPolicy{value: 0.0001 ether}(
            flightId,
            0.001 ether,
            uint64(block.timestamp + 10_000),
            q,
            sig
        );

        // 3. Oracle stub submits delayed flight observation
        registry.submitObservation(flightId, 85, "v1.0.0", inputHash);

        vm.stopBroadcast();

        console2.log("Seeded by:", admin);
        console2.log("Created Policy ID:", policyId);
        console2.logBytes32(flightId);
    }
}

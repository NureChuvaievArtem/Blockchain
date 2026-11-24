// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title IFlightOracleRegistry
/// @notice Interface for the multi-source flight oracle and ML model registry.
interface IFlightOracleRegistry {
    /// @notice Checks whether a model hash is registered and active.
    /// @param modelHash SHA-256 hash of the serialized ML pipeline.
    function isModelActive(bytes32 modelHash) external view returns (bool);

    /// @notice Returns finalization status, delay outcome, and active dispute flag for a flight.
    /// @param flightId Unique flight identifier (e.g. keccak256 of carrier+flight+date).
    function isFlightFinalized(bytes32 flightId)
        external
        view
        returns (bool finalized, bool delayed, bool disputed);
}

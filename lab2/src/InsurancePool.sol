// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {IInsurancePool} from "./interfaces/IInsurancePool.sol";

/// @title InsurancePool
/// @notice Manages LP liquidity, collateral utilization limits, and Pull-Payment payouts.
contract InsurancePool is IInsurancePool, AccessControl, Pausable, ReentrancyGuard {
    bytes32 public constant PAUSER_ROLE = keccak256("PAUSER_ROLE");
    bytes32 public constant POLICY_MANAGER_ROLE = keccak256("POLICY_MANAGER_ROLE");
    uint16 public constant BPS_DENOMINATOR = 10_000;
    uint16 public constant MAX_ALLOWED_UTILIZATION_BPS = 9_500;

    uint256 public totalAssets;
    uint256 public totalLockedCollateral;
    uint256 public totalShares;
    uint256 public totalPendingPayouts;
    uint16 public maxUtilizationBps;

    mapping(address => uint256) public lpShares;
    mapping(address => uint256) public pendingPayouts;

    event LiquidityDeposited(address indexed provider, uint256 amount, uint256 sharesMinted);
    event LiquidityWithdrawn(address indexed provider, uint256 sharesBurned, uint256 amount);
    event PremiumReceived(uint256 amount);
    event CollateralLocked(uint256 amount, uint256 totalLocked);
    event CollateralReleased(uint256 amount, uint256 totalLocked);
    event PayoutCredited(address indexed holder, uint256 amount);
    event PayoutClaimed(address indexed holder, uint256 amount);
    event MaxUtilizationUpdated(uint16 oldBps, uint16 newBps);

    error ZeroAmount();
    error InsufficientShares(uint256 requested, uint256 available);
    error InsufficientFreeLiquidity(uint256 requested, uint256 available);
    error UtilizationLimitExceeded(uint256 nextLocked, uint256 maxAllowed);
    error InsufficientLockedCollateral(uint256 requested, uint256 locked);
    error NothingToClaim();
    error TransferFailed();
    error InvalidUtilizationBps(uint16 bps);
    error DirectTransferNotAllowed();

    /// @notice Initializes the pool with admin and maximum utilization ratio (default 8000 bps = 80%).
    /// @param admin Address receiving DEFAULT_ADMIN_ROLE and PAUSER_ROLE.
    /// @param maxUtilizationBps_ Initial utilization cap in basis points.
    constructor(address admin, uint16 maxUtilizationBps_) {
        if (maxUtilizationBps_ == 0 || maxUtilizationBps_ > MAX_ALLOWED_UTILIZATION_BPS) {
            revert InvalidUtilizationBps(maxUtilizationBps_);
        }
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(PAUSER_ROLE, admin);
        maxUtilizationBps = maxUtilizationBps_;
    }

    /// @notice Rejects direct plain ETH transfers to preserve share accounting.
    receive() external payable {
        revert DirectTransferNotAllowed();
    }

    /// @notice Deposits ETH into the insurance pool and mints proportional LP shares.
    function depositLiquidity() external payable nonReentrant whenNotPaused returns (uint256 shares) {
        if (msg.value == 0) revert ZeroAmount();

        if (totalShares == 0 || totalAssets == 0) {
            shares = msg.value;
        } else {
            shares = (msg.value * totalShares) / totalAssets;
        }
        if (shares == 0) revert ZeroAmount();

        totalAssets += msg.value;
        totalShares += shares;
        lpShares[msg.sender] += shares;

        emit LiquidityDeposited(msg.sender, msg.value, shares);
    }

    /// @notice Burns LP shares and withdraws proportional free liquidity.
    /// @param shares Number of LP shares to redeem.
    function withdrawLiquidity(uint256 shares) external nonReentrant returns (uint256 amount) {
        if (shares == 0) revert ZeroAmount();
        uint256 userShares = lpShares[msg.sender];
        if (shares > userShares) revert InsufficientShares(shares, userShares);

        amount = (shares * totalAssets) / totalShares;
        uint256 free = availableLiquidity();
        if (amount > free) revert InsufficientFreeLiquidity(amount, free);

        uint256 nextAssets = totalAssets - amount;
        uint256 maxAllowedLocked = (nextAssets * maxUtilizationBps) / BPS_DENOMINATOR;
        if (totalLockedCollateral > maxAllowedLocked) {
            revert UtilizationLimitExceeded(totalLockedCollateral, maxAllowedLocked);
        }

        lpShares[msg.sender] = userShares - shares;
        totalShares -= shares;
        totalAssets = nextAssets;

        emit LiquidityWithdrawn(msg.sender, shares, amount);

        (bool ok,) = payable(msg.sender).call{value: amount}("");
        if (!ok) revert TransferFailed();
    }

    /// @inheritdoc IInsurancePool
    function receivePremium() external payable override onlyRole(POLICY_MANAGER_ROLE) {
        if (msg.value == 0) revert ZeroAmount();
        totalAssets += msg.value;
        emit PremiumReceived(msg.value);
    }

    /// @inheritdoc IInsurancePool
    function lockCollateral(uint256 amount) external override onlyRole(POLICY_MANAGER_ROLE) {
        if (amount == 0) revert ZeroAmount();
        uint256 nextLocked = totalLockedCollateral + amount;
        uint256 maxAllowed = (totalAssets * maxUtilizationBps) / BPS_DENOMINATOR;
        if (nextLocked > maxAllowed) revert UtilizationLimitExceeded(nextLocked, maxAllowed);

        totalLockedCollateral = nextLocked;
        emit CollateralLocked(amount, nextLocked);
    }

    /// @inheritdoc IInsurancePool
    function releaseCollateral(uint256 amount) external override onlyRole(POLICY_MANAGER_ROLE) {
        if (amount == 0) revert ZeroAmount();
        if (amount > totalLockedCollateral) {
            revert InsufficientLockedCollateral(amount, totalLockedCollateral);
        }
        totalLockedCollateral -= amount;
        emit CollateralReleased(amount, totalLockedCollateral);
    }

    /// @inheritdoc IInsurancePool
    function creditPayout(address holder, uint256 amount) external override onlyRole(POLICY_MANAGER_ROLE) {
        if (amount == 0) revert ZeroAmount();
        if (amount > totalLockedCollateral) {
            revert InsufficientLockedCollateral(amount, totalLockedCollateral);
        }
        totalLockedCollateral -= amount;
        totalAssets -= amount;
        pendingPayouts[holder] += amount;
        totalPendingPayouts += amount;

        emit PayoutCredited(holder, amount);
    }

    /// @notice Claims accumulated policy payouts using Pull Payments (CEI + nonReentrant).
    function claimPayout() external nonReentrant {
        uint256 amount = pendingPayouts[msg.sender];
        if (amount == 0) revert NothingToClaim();

        pendingPayouts[msg.sender] = 0;
        totalPendingPayouts -= amount;

        emit PayoutClaimed(msg.sender, amount);

        (bool ok,) = payable(msg.sender).call{value: amount}("");
        if (!ok) revert TransferFailed();
    }

    /// @notice Updates maximum pool utilization cap (admin only).
    /// @param newBps New utilization cap in basis points (1..9500).
    function setMaxUtilizationBps(uint16 newBps) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (newBps == 0 || newBps > MAX_ALLOWED_UTILIZATION_BPS) {
            revert InvalidUtilizationBps(newBps);
        }
        uint16 old = maxUtilizationBps;
        maxUtilizationBps = newBps;
        emit MaxUtilizationUpdated(old, newBps);
    }

    /// @notice Pauses new liquidity deposits.
    function pause() external onlyRole(PAUSER_ROLE) {
        _pause();
    }

    /// @notice Unpauses liquidity deposits.
    function unpause() external onlyRole(PAUSER_ROLE) {
        _unpause();
    }

    /// @notice Returns free (unlocked) liquidity available for withdrawal or new policies.
    function availableLiquidity() public view returns (uint256) {
        if (totalAssets <= totalLockedCollateral) return 0;
        return totalAssets - totalLockedCollateral;
    }
}

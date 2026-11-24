export const DEFAULT_CONTRACTS = {
  pool: import.meta.env.VITE_POOL_ADDRESS || "0x74684591eCd604b39386123FB9e47748A4298122",
  registry: import.meta.env.VITE_REGISTRY_ADDRESS || "0x963e8F79262c057D7Bb89A81753bAECe13cF0F86",
  manager: import.meta.env.VITE_MANAGER_ADDRESS || "0x669f802931c2800B29026112a8D3AA4844039450",
};

export const API_BASE = import.meta.env.VITE_API_URL || "http://127.0.0.1:8000";

export const POOL_ABI = [
  "function totalAssets() view returns (uint256)",
  "function totalLockedCollateral() view returns (uint256)",
  "function availableLiquidity() view returns (uint256)",
  "function lpShares(address) view returns (uint256)",
  "function pendingPayouts(address) view returns (uint256)",
  "function depositLiquidity() payable returns (uint256)",
  "function withdrawLiquidity(uint256 shares) returns (uint256)",
  "function claimPayout()",
];

export const REGISTRY_ABI = [
  "function isModelActive(bytes32 modelHash) view returns (bool)",
  "function hasRole(bytes32 role, address account) view returns (bool)",
  "function ORACLE_ROLE() view returns (bytes32)",
  "function DEFAULT_ADMIN_ROLE() view returns (bytes32)",
  "function registerModel(string version, bytes32 modelHash, string ipfsCid)",
  "function submitObservation(bytes32 flightId, uint16 delayMin, string modelVersion, bytes32 inputHash)",
  "function openDispute(bytes32 flightId, string evidenceCid) payable",
  "event ModelRegistered(bytes32 indexed modelHash, string version, string ipfsCid)",
  "event ObservationSubmitted(bytes32 indexed flightId, address indexed oracle, uint16 delayMin, string modelVersion, bytes32 inputHash)",
];

export const MANAGER_ABI = [
  "function nextPolicyId() view returns (uint256)",
  "function getPolicies(uint256 offset, uint256 limit) view returns (tuple(address holder, uint96 payout, uint96 premium, uint64 departureTs, uint8 state, bytes32 flightId, bytes32 modelHash)[])",
  "function buyPolicy(bytes32 flightId, uint96 payout, uint64 departureTs, tuple(bytes32 flightId, uint96 payout, uint96 premium, uint64 deadline, bytes32 modelHash) quote, bytes signature) payable returns (uint256)",
  "function settlePolicy(uint256 policyId)",
  "event PolicyCreated(uint256 indexed policyId, address indexed holder, bytes32 indexed flightId, uint96 payout, uint96 premium, bytes32 modelHash)",
];

export const POLICY_STATES = ["Active", "Disputed", "PaidOut", "Expired"];

const KNOWN_ERRORS: Record<string, string> = {
  // PolicyManager
  InvalidSignature: "Недійсний EIP-712 підпис котирування (ціна не підтверджена оракулом).",
  "0x8baa579f": "Недійсний EIP-712 підпис котирування (ціна не підтверджена оракулом).",
  QuoteExpired: "Термін дії котирування (10 хв) вичерпано. Запросіть нову ціну.",
  "0x810e78c7": "Термін дії котирування (10 хв) вичерпано. Запросіть нову ціну.",
  QuoteAlreadyUsed: "Це котирування вже було використане для купівлі поліса.",
  "0xe6b79916": "Це котирування вже було використане для купівлі поліса.",
  InvalidQuoteParameters: "Параметри котирування не збігаються з параметрами поліса.",
  "0x9d2b9b79": "Параметри котирування не збігаються з параметрами поліса.",
  ModelNotActive: "Версія ML-моделі не зареєстрована або деактивована в FlightOracleRegistry.",
  "0x5271c8a7": "Версія ML-моделі не зареєстрована або деактивована в FlightOracleRegistry.",
  DepartureTooSoon: "До вильоту менше 2 годин (захист від інсайдерської купівлі).",
  "0x2bc231cf": "До вильоту менше 2 годин (захист від інсайдерської купівлі).",
  InvalidPolicyState: "Поліс уже розраховано або він перебуває в іншому стані.",
  "0x24255074": "Поліс уже розраховано або він перебуває в іншому стані.",
  PolicyNotFound: "Поліс із таким ID не знайдено.",
  "0x43bebf4a": "Поліс із таким ID не знайдено.",
  FlightNotFinalized: "Подія ще не фіналізована оракулом (потрібен кворум або завершення вікна оскарження).",
  "0xa80a1032": "Подія ще не фіналізована оракулом (потрібен кворум або завершення вікна оскарження).",
  // InsurancePool
  UtilizationLimitExceeded: "Перевищено 80% ліміт завантаження страхового пулу (внесіть ліквідність LP або зменшіть виплату).",
  "0x67d19445": "Перевищено 80% ліміт завантаження страхового пулу (внесіть ліквідність LP або зменшіть виплату).",
  InsufficientFreeLiquidity: "Недостатньо вільної ліквідності в пулі.",
  "0x95206785": "Недостатньо вільної ліквідності в пулі.",
  InsufficientShares: "Недостатньо LP-часток для виведення.",
  "0xcb1d8bba": "Недостатньо LP-часток для виведення.",
  NothingToClaim: "На вашому балансі немає нарахованих виплат для виведення.",
  "0x969bf728": "На вашому балансі немає нарахованих виплат для виведення.",
  ZeroAmount: "Сума має бути більшою за нуль.",
  "0x1f2a2005": "Сума має бути більшою за нуль.",
  // FlightOracleRegistry
  DuplicateOracleVote: "Цей оракул уже подавав спостереження для обраного рейсу.",
  "0x9419a1f4": "Цей оракул уже подавав спостереження для обраного рейсу (оберіть інший поліс).",
  QuorumAlreadyReached: "Кворум оракулів для цього рейсу вже досягнуто.",
  "0xbd7ffbc2": "Кворум оракулів для цього рейсу вже досягнуто.",
  QuorumNotReached: "Ще не зібрано достатньо голосів оракулів (кворум).",
  "0x0c948eac": "Ще не зібрано достатньо голосів оракулів (кворум).",
  ModelAlreadyRegistered: "Ця версія ML-моделі вже зареєстрована в блокчейні.",
  "0x94c5f3c8": "Ця версія ML-моделі вже зареєстрована в блокчейні.",
  ChallengeWindowClosed: "Вікно оскарження результату вже закрито.",
  "0x8da5bdf5": "Вікно оскарження результату вже закрито.",
  AccessControlUnauthorizedAccount: "Недостатньо прав (відсутня роль у контракті).",
  // Wallet / RPC
  ACTION_REJECTED: "Транзакцію скасовано користувачем у MetaMask.",
  "User denied": "Транзакцію скасовано користувачем у MetaMask.",
  "insufficient funds": "Недостатньо тестового Sepolia ETH на гаманці для оплати суми та газу.",
};

export function decodeError(err: unknown): string {
  const msg = err instanceof Error ? err.message : String(err);
  for (const [key, human] of Object.entries(KNOWN_ERRORS)) {
    if (msg.includes(key)) return human;
  }
  return msg.length > 180 ? msg.slice(0, 180) + "..." : msg;
}

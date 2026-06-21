/** Підказки для метрик research-pipeline (tooltip / title). */
export const RESEARCH_METRIC_TIPS = {
  phase:
    "Поточна стадія DAG: планування → збір → верифікація → синтез → звіт.",
  cycle:
    "Номер макро-циклу дослідження. Кожен цикл: план вузлів → збір фактів → верифікація → конвергенція.",
  score:
    "Оцінка конвергенції (ΔI): наскільки новий цикл змінив ентропію зібраних фактів.",
  nodes:
    "Вузли DAG — підтеми дослідження. Агент розбиває запит і перевіряє їх параллельно.",
  facts:
    "Факти, зібрані Guide з джерел (web/memory). Не скидаються при відхиленні Auditor.",
  factsVerified:
    "Факти, які Auditor схвалив (weight ≥ 0.3, джерело, score ≥ 0.6).",
  verified:
    "Скільки вузлів DAG уже верифіковано Auditor (статус approved або written).",
  agentStep:
    "Мікро-крок: раунд LLM + tool всередині поточної ролі. Ліміт — DEEP_RESEARCH_* у .env.",
  prePlan:
    "План DAG ще не зафіксовано — ChiefEditor формує вузли (memory/workspace, без web fetch).",
  entropy:
    "H — live-ентропія розподілу зібраних фактів. 0, якщо ще нічого не зібрано.",
  activity: "Фаза pipeline і номер макро-циклу.",
};

/** Людиночитні назви фаз backend ResearchPhase. */
export const RESEARCH_PHASE_LABELS = {
  intake: "старт",
  planning: "планування",
  information_retrieval: "збір даних",
  deep_analysis: "аналіз",
  hypothesis_testing: "гіпотези",
  verification_evidence: "верифікація джерел",
  synthesis: "синтез",
  verification_claims: "перевірка тверджень",
  knowledge_organization: "організація знань",
  evaluate_convergence: "конвергенція",
  iterative_deepening: "поглиблення",
  final_report: "звіт",
  hitl: "очікування схвалення",
  done: "завершено",
  failed: "збій",
  cancelled: "зупинено",
};

/** Коротка англ. назва фази для рядка «research: planning · цикл N». */
export const RESEARCH_PHASE_SHORT = {
  intake: "intake",
  planning: "planning",
  information_retrieval: "retrieval",
  deep_analysis: "analysis",
  hypothesis_testing: "hypotheses",
  verification_evidence: "verify",
  synthesis: "synthesis",
  verification_claims: "claims",
  knowledge_organization: "knowledge",
  evaluate_convergence: "convergence",
  iterative_deepening: "deepening",
  final_report: "report",
  hitl: "hitl",
};

/** Підрахунок верифікованих вузлів з dag_nodes (fallback якщо API не дав nodes_verified). */
function countVerifiedNodes(dagNodes) {
  if (!Array.isArray(dagNodes)) return 0;
  return dagNodes.filter((n) => n?.status === "approved" || n?.status === "written").length;
}

/** @param {string} [phase] */
export function researchPhaseLabel(phase) {
  if (!phase) return "дослідження";
  return RESEARCH_PHASE_LABELS[phase] ?? phase.replaceAll("_", " ");
}

/** @param {string} [phase] */
export function researchPhaseShort(phase) {
  if (!phase) return "planning";
  return RESEARCH_PHASE_SHORT[phase] ?? phase.replaceAll("_", " ");
}

/**
 * Стабільний верхній рядок: research: planning · цикл 1
 * @param {string} [pipelinePhase]
 * @param {number} [cycle]
 * @param {boolean} [isFinalizing]
 */
export function formatResearchCycleLine(pipelinePhase, cycle = 1, isFinalizing = false) {
  if (isFinalizing) return "research · формую звіт…";
  const c = Math.max(Number(cycle) || 1, 1);
  return `research: ${researchPhaseShort(pipelinePhase)} · цикл ${c}`;
}

/** Fallback якщо backend ще не надіслав max_steps (SSE / status poll). */
export function researchMaxAgentSteps(pipelinePhase, researchRole = "") {
  const role = String(researchRole || "").toLowerCase();
  if (pipelinePhase === "planning" || role === "chief_editor") return 10;
  return 25;
}

/** @param {number} backendMax @param {string} [pipelinePhase] @param {string} [researchRole] */
export function resolveResearchMaxSteps(backendMax, pipelinePhase = "", researchRole = "") {
  const n = Number(backendMax);
  if (Number.isFinite(n) && n > 0) return n;
  return researchMaxAgentSteps(pipelinePhase, researchRole);
}

/**
 * @param {{
 *   pipelinePhase?: string,
 *   metrics?: Record<string, unknown> | null,
 *   agentStep?: number,
 *   agentMaxSteps?: number,
 *   isFinalizing?: boolean,
 *   researchRole?: string,
 *   lastTool?: string,
 * }} ctx
 */
export function formatResearchProgressSummary(ctx) {
  const {
    pipelinePhase = "",
    metrics = null,
    agentStep = 0,
    agentMaxSteps = 0,
    isFinalizing = false,
    researchRole = "",
    lastTool = "",
  } = ctx;

  const cycle = Number(metrics?.iterations ?? 0) || 1;
  const headline = formatResearchCycleLine(pipelinePhase, cycle, isFinalizing);
  const maxSteps = resolveResearchMaxSteps(agentMaxSteps, pipelinePhase, researchRole);
  const step = agentStep > 0 ? agentStep : "?";
  const roleHint = researchRole ? `${researchRole} · ` : "";

  if (isFinalizing) {
    return {
      headline,
      detail: "Синтез наявних даних без нового пошуку",
      phaseLabel: "звіт",
      showPrePlan: false,
      showDagProgress: false,
    };
  }

  const total = Number(metrics?.nodes_total ?? 0);
  const verified = Number(metrics?.nodes_verified ?? metrics?.claims_verified ?? 0);
  const collected = Number(metrics?.facts_collected ?? metrics?.sources_count ?? 0);
  const factsVerified = Number(metrics?.facts_verified ?? 0);
  const phaseLabel = researchPhaseLabel(pipelinePhase);

  let detail = `${roleHint}крок ${step}/${maxSteps}`;
  if (lastTool) detail += ` · ${lastTool}`;

  if (total > 0) {
    const factsPart =
      factsVerified > 0 && factsVerified !== collected
        ? `${collected} зібрано · ${factsVerified} вериф.`
        : `${collected} зібрано`;
    detail = `${roleHint}крок ${step}/${maxSteps} · ${verified}/${total} вериф. вузлів · ${factsPart}`;
    if (lastTool) detail += ` · ${lastTool}`;
  } else if (pipelinePhase === "planning") {
    detail = `${roleHint}крок ${step}/${maxSteps} · план DAG формується`;
    if (lastTool) detail += ` · ${lastTool}`;
  }

  return {
    headline,
    detail,
    phaseLabel,
    showPrePlan: total === 0,
    showDagProgress: total > 0,
    verified,
    total,
    facts: collected,
    factsVerified,
    cycle,
    agentStep: step,
    agentMaxSteps: maxSteps,
  };
}

/** Дзеркало backend research_quality_from_status для polling pipeline status. */
export function researchQualityFromStatus(status) {
  const nodes = status.dag_nodes ?? [];
  const totalNodes = Array.isArray(nodes) ? nodes.length : 0;
  const verified = Number(
    status.nodes_verified ?? status.claims_verified ?? countVerifiedNodes(nodes),
  );
  const rejected = Number(
    status.nodes_rejected ??
      status.claims_rejected ??
      nodes.filter((n) => n?.status === "rejected").length,
  );
  const factsCollected = Number(
    status.facts_collected ?? status.documents ?? status.findings ?? 0,
  );
  const factsVerified = Number(status.facts_verified ?? 0);
  const entropy = Number(status.entropy ?? 0);
  const progress = totalNodes > 0 ? verified / totalNodes : 0;
  return {
    confidence: Math.max(0, Math.min(1, progress)),
    confidence_label: progress >= 0.75 ? "high" : progress >= 0.45 ? "medium" : "low",
    iterations: Number(status.iteration ?? 0),
    claims_verified: verified,
    claims_rejected: rejected,
    sources_count: factsCollected,
    facts_collected: factsCollected,
    facts_verified: factsVerified,
    entropy,
    nodes_total: totalNodes,
    nodes_verified: verified,
    nodes_rejected: rejected,
    pipeline_phase: status.phase ?? "",
    agent_max_steps: Number(status.agent_max_steps ?? 0),
    task_mode: "research",
  };
}


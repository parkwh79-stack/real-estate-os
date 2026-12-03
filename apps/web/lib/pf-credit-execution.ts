import { apiBase, authHeaders } from "./auth-client";
import { backendErrorMessageForResponse } from "./backend-error";

type PfPrerequisite = { podKey: string; status: string };
type PfMissingInput = { itemId: string; domain: string; description: string; acceptableSources: string[] };
type PfCashFlowReference = { calculationRunId: string; periodCount: number | null; calendarStart: string; analysisOnly: boolean };
export type PfCreditReadiness = {
  message: string;
  dependencies: PfPrerequisite[];
  missingInputs: PfMissingInput[];
  cashFlowReference: PfCashFlowReference | null;
  landEvidenceUnavailable: boolean;
  cashFlowReferenceUnavailable: boolean;
};

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function readPfCreditReadiness(value: unknown): PfCreditReadiness {
  const body = asRecord(value);
  const dependencies = (Array.isArray(body.dependencies) ? body.dependencies : []).map((item: unknown) => {
    const row = asRecord(item);
    return { podKey: text(row.podKey), status: text(row.status) };
  }).filter((row) => row.podKey && row.status);
  const missingInputs = (Array.isArray(body.missingInputs) ? body.missingInputs : []).map((item: unknown) => {
    const row = asRecord(item);
    return {
      itemId: text(row.itemId), domain: text(row.domain), description: text(row.description),
      acceptableSources: (Array.isArray(row.acceptableSources) ? row.acceptableSources : []).map(text).filter(Boolean),
    };
  }).filter((row) => row.description);
  const cashflow = asRecord(body.cashFlowReference);
  const calculationRunId = text(cashflow.calculationRunId);
  const periodCount = typeof cashflow.periodCount === "number" && Number.isSafeInteger(cashflow.periodCount) && cashflow.periodCount > 0
    ? cashflow.periodCount : null;
  return {
    message: text(body.message),
    landEvidenceUnavailable: body.landEvidenceStatus === "unavailable",
    cashFlowReferenceUnavailable: body.cashFlowReferenceStatus === "unavailable",
    dependencies,
    missingInputs,
    cashFlowReference: calculationRunId
      ? { calculationRunId, periodCount, calendarStart: text(cashflow.calendarStart), analysisOnly: cashflow.analysisOnly === true }
      : null,
  };
}

export async function executePfCreditPod(projectId: string, actor: string, workflowTrack?: string): Promise<PfCreditReadiness | null> {
  const response = await fetch(apiBase + "/projects/" + encodeURIComponent(projectId) + "/chief-orchestration/run-pod", {
    method: "POST",
    cache: "no-store",
    headers: { ...authHeaders(actor), "Content-Type": "application/json" },
    body: JSON.stringify({ podKey: "pf_credit", workflowTrack }),
  });
  if (response.ok) return null;
  if (response.status === 409) {
    const body = asRecord(await response.clone().json().catch(() => null));
    const detail = asRecord(body.detail);
    if (detail.error === "pod_dependencies_incomplete" || detail.error === "pod_inputs_missing" || detail.error === "pod_upstream_artifact_unverified") {
      return readPfCreditReadiness(detail);
    }
  }
  throw new Error(await backendErrorMessageForResponse(response, { action: "PF 검토 실행" }));
}

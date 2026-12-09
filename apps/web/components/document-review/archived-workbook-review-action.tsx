import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth/auth-context";
import { ProjectWorkspaceLink } from "../layout/project-workspace-link";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { hasPermission } from "../../lib/authorization";
import { backendErrorMessageForResponse } from "../../lib/backend-error";
import { asRecord, errorMessage, type JsonRecord } from "../../lib/document-review-workspace";

type Archive = { projectId: string; archiveId: string; archiveVersionId: string };
type WorkbookAction = "diagnose" | "validate" | "save";

function countLabel(value: unknown) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value.toLocaleString("ko-KR") + "건" : "미확인";
}

function FormulaIntegrity({ result }: { result: JsonRecord }) {
  const formula = asRecord(result.formulaIntegrity);
  const cachedErrorCounts = Object.entries(asRecord(formula.cachedErrorCounts));
  const sheetErrorCounts = (Array.isArray(formula.sheetErrorCounts) ? formula.sheetErrorCounts : [])
    .map(asRecord).filter((row) => typeof row.sheetName === "string");
  const samples = [
    ["끊어진 참조", formula.formulaRefSamples],
    ["저장 결과 오류", formula.cachedErrorSamples],
  ].flatMap(([label, records]) => (Array.isArray(records) ? records.slice(0, 5) : []).flatMap((value: unknown) => {
    const cell = asRecord(value);
    return typeof cell.sheetName === "string" && typeof cell.cell === "string"
      ? [{ label: String(label), sheet: cell.sheetName, cell: cell.cell, value: typeof cell.value === "string" ? cell.value : null }]
      : [];
  }));
  return <div className="space-y-2">
    <p className="font-semibold" role="status">{formula.hasBlockingFormulaErrors === true ? "수식 오류가 있어 정식 입력 승인 전에 수정이 필요합니다."
      : formula.hasBlockingFormulaErrors === false ? "검사한 범위에서 승인을 막는 수식 오류가 발견되지 않았습니다."
        : "이 검증에서 수식 오류 여부를 확인하지 못했습니다."}</p>
    <ul className="flex flex-wrap gap-x-4 gap-y-1">
      <li>검사한 수식 {countLabel(formula.formulaCount)}</li>
      <li>끊어진 참조 {countLabel(formula.formulaRefCount)}</li>
      {cachedErrorCounts.map(([code, count]) => <li key={code}>저장 결과 {code} {countLabel(count)}</li>)}
    </ul>
    {formula.scanStatus === "partial" ? <p>보관본의 일부 범위만 검사했습니다. 한도를 넘긴 셀은 원본에서 확인하세요.</p> : null}
    {formula.sheetErrorCountsTruncated === true ? <p>시트별 표에는 오류가 발견된 첫 100개 시트까지 표시합니다.</p> : null}
    {Array.isArray(formula.scopedSheetNames) ? <p className="break-words">검사 시트 {formula.scopedSheetNames.join(", ")}</p> : null}
    {sheetErrorCounts.length > 0 ? <div className="overflow-x-auto">
      <table className="w-full min-w-80 border-collapse text-left">
        <caption className="mb-1 text-left font-semibold">시트별 수식 오류</caption>
        <thead className="border-b border-slate-200 dark:border-slate-700">
          <tr>
            <th scope="col" className="pr-2">시트</th>
            <th scope="col" className="pr-2">오류 셀</th>
            <th scope="col" className="pr-2">저장 결과 오류</th>
            <th scope="col" className="pr-2">끊어진 참조</th>
            <th scope="col">중복</th>
          </tr>
        </thead>
        <tbody>
          {sheetErrorCounts.map((row) => <tr key={String(row.sheetName)} className="border-b border-slate-200 dark:border-slate-700">
            <th scope="row" className="break-words py-1 pr-2 font-normal">{String(row.sheetName)}</th>
            <td className="pr-2 tabular-nums">{countLabel(row.affectedCellCount)}</td>
            <td className="pr-2 tabular-nums">{countLabel(row.cachedErrorCount)}</td>
            <td className="pr-2 tabular-nums">{countLabel(row.formulaRefCount)}</td>
            <td className="tabular-nums">{countLabel(row.overlapCount)}</td>
          </tr>)}
        </tbody>
      </table>
      <p className="mt-1">한 셀에 두 오류가 있으면 오류 셀은 한 번만 셉니다.</p>
    </div> : null}
    {samples.length > 0 ? <details>
      <summary className="cursor-pointer font-semibold">수식 오류가 발생한 시트·셀 보기</summary>
      <ul className="mt-2 space-y-1">
        {samples.map(({ label, sheet, cell, value }, index) => <li key={index} className="break-words">{sheet}!{cell} · {label}{value ? " " + value : ""}</li>)}
      </ul>
    </details> : null}
  </div>;
}

function ReviewAction({ projectId, archiveId, archiveVersionId }: Archive) {
  const controllerRef = useRef<AbortController | null>(null);
  const [pending, setPending] = useState<WorkbookAction | null>(null);
  const [validated, setValidated] = useState<JsonRecord | null>(null);
  const [diagnosis, setDiagnosis] = useState<JsonRecord | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => () => controllerRef.current?.abort(), []);

  async function run(action: WorkbookAction) {
    if (controllerRef.current || (action === "save" && (!validated || saved))) return;
    const controller = new AbortController();
    controllerRef.current = controller;
    setPending(action);
    setError(null);
    if (action === "validate") {
      setValidated(null);
      setDiagnosis(null);
      setSaved(false);
    }
    if (action === "diagnose") setDiagnosis(null);
    try {
      const validation = action === "validate";
      const diagnostics = action === "diagnose";
      const path = diagnostics ? "validate-archive?diagnostics_only=true" : validation ? "validate-archive" : "import-candidate";
      const response = await fetch(apiBase + "/projects/" + encodeURIComponent(projectId) + "/feasibility-workbook/" + path, {
        method: "POST",
        cache: "no-store",
        headers: { ...authHeaders("web"), "Content-Type": "application/json" },
        body: JSON.stringify(action !== "save"
          ? { archiveId, expectedArchiveVersionId: archiveVersionId }
          : { sourceDocument: validated?.upload, validation: validated?.validation, feasibilityStudyV2Draft: validated?.feasibilityStudyV2Draft }),
        signal: controller.signal,
      });
      if (!response.ok) {
        if (response.status === 409) throw new Error("보관 버전 또는 프로젝트가 변경되었습니다. 원본을 다시 읽고 재검증해 주세요.");
        if (validation && response.status === 422) {
          const body = asRecord(await response.json().catch(() => null));
          const detail = asRecord(body.detail);
          if (!controller.signal.aborted && Object.keys(asRecord(detail.formulaIntegrity)).length) {
            setDiagnosis(detail);
          }
          throw new Error(detail.validationStatus === "needs_mapping"
            ? "원본의 시트·셀·단위를 사업수지 항목에 연결해야 합니다. 원본값 추출로 검토할 값을 확인할 수 있습니다."
            : "이 Excel에서 사업수지 검토 후보를 준비하지 못했습니다. 원본 형식과 수식을 확인하거나 정정본을 올려 주세요.");
        }
        throw new Error(await backendErrorMessageForResponse(response, {
          action: diagnostics ? "원본 수식 검사" : validation ? "보관 Excel 재검증" : "사업수지 검토 후보 변경",
        }));
      }
      const body = asRecord(await response.json());
      if (controller.signal.aborted) return;
      if (diagnostics) {
        if (body.schemaVersion !== "realytics-workbook-formula-diagnostics-v1" || body.projectId !== projectId
          || body.archiveId !== archiveId || body.archiveVersionId !== archiveVersionId || body.analysisOnly !== true
          || body.recalculated !== false || typeof asRecord(body.formulaIntegrity).hasBlockingFormulaErrors !== "boolean") {
          throw new Error("선택한 보관본과 수식 검사 결과의 버전·출처를 확인할 수 없습니다. 원본을 다시 읽어 주세요.");
        }
        setDiagnosis(body);
      } else if (validation) {
        const upload = asRecord(body.upload);
        const result = asRecord(body.validation);
        const draft = asRecord(body.feasibilityStudyV2Draft);
        if (body.project_id !== projectId || draft.project_id !== projectId || draft.version !== "realytics-feasibility-study-v2"
          || upload.archiveId !== archiveId || upload.originalFileHash !== archiveId || upload.archiveVersionId !== archiveVersionId
          || result.sourceDocumentHash !== archiveId || (result.status !== "passed" && result.status !== "needs_review")
          || typeof upload.feasibilityStudyV2DraftHash !== "string" || !/^[0-9a-f]{64}$/i.test(upload.feasibilityStudyV2DraftHash)) {
          throw new Error("선택한 보관본과 검증 결과의 버전·출처를 확인할 수 없습니다. 원본을 다시 읽어 주세요.");
        }
        setValidated(body);
      } else {
        if (body.projectId !== projectId || body.status !== "candidate" || body.authoritative !== false || typeof body.importId !== "string") {
          throw new Error("저장 결과를 확인하지 못했습니다. 사업수지 검토에서 현재 후보를 확인해 주세요.");
        }
        setSaved(true);
      }
    } catch (caught) {
      if (!controller.signal.aborted) {
        setError(errorMessage(caught));
        if (action === "save") setValidated(null);
      }
    } finally {
      if (!controller.signal.aborted) {
        controllerRef.current = null;
        setPending(null);
      }
    }
  }

  return <section aria-label="보관 사업수지 검증" className="space-y-3 border-b border-slate-200 bg-slate-50 px-4 py-3 text-xs leading-5 text-slate-700 dark:border-slate-800 dark:bg-slate-900 dark:text-slate-200">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-bold">사업수지 수식 검증</h3>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={pending !== null} onClick={() => void run("diagnose")} className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 font-semibold disabled:opacity-40 dark:border-slate-700 dark:bg-slate-950">
          {pending === "diagnose" ? "검사 중…" : "원본 수식 검사"}
        </button>
        <button type="button" disabled={pending !== null} onClick={() => void run("validate")} className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 font-semibold disabled:opacity-40 dark:border-slate-700 dark:bg-slate-950">
          {pending === "validate" ? "검증 중…" : "보관 Excel 재검증"}
        </button>
      </div>
    </div>
    {error ? <p role="alert" className="text-rose-700 dark:text-rose-300">{error}</p> : null}
    {diagnosis || validated ? <FormulaIntegrity result={diagnosis ?? asRecord(validated?.validation)} /> : null}
    {diagnosis?.schemaVersion === "realytics-workbook-formula-diagnostics-v1" ? <p>저장된 수식과 오류를 검사했습니다. Excel 수식 재계산은 별도입니다.</p> : null}
    {validated && !saved ? <div className="space-y-2">
      <p>이 원본을 현재 사업수지 검토 후보로 지정합니다. 정식 입력 승인과 저장된 계산은 별도입니다.</p>
      <button type="button" disabled={pending !== null} onClick={() => void run("save")} className="min-h-9 rounded-lg bg-blue-700 px-3 font-semibold text-white disabled:opacity-40">
        {pending === "save" ? "후보 저장 중…" : "현재 검토 후보를 이 원본으로 바꾸기"}
      </button>
    </div> : null}
    {saved ? <p role="status" className="font-semibold text-emerald-700 dark:text-emerald-300">이 원본을 현재 사업수지 검토 후보로 저장했습니다.</p> : null}
    {(error || diagnosis || validated || saved) ? <ProjectWorkspaceLink projectId={projectId} path="input-package" className="inline-flex min-h-8 items-center font-semibold text-blue-700 underline dark:text-blue-300">
      자료 입력에서 정정본 추가·사업수지 검토
    </ProjectWorkspaceLink> : null}
  </section>;
}

export function ArchivedWorkbookReviewAction(archive: Archive) {
  const { status, permissions, user } = useAuth();
  if (status !== "authenticated" || !hasPermission(permissions, "project:analyze") || !hasPermission(permissions, "evidence:read")) return null;
  return <ReviewAction key={JSON.stringify([user?.tenantId, user?.userId, archive.projectId, archive.archiveId, archive.archiveVersionId])} {...archive} />;
}

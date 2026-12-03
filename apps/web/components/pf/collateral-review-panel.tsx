"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useState, type FormEvent, type ReactNode } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { backendErrorMessageForResponse } from "../../lib/backend-error";

type ArchiveOption = { archiveId: string; fileName: string };
type DocumentInput = { archiveId: string; location: string; pnus: string[] };
type AppraisalInput = DocumentInput & { valuationDate: string; amountKrw?: number | null };
type ReviewInput = { lender: DocumentInput; appraisal: AppraisalInput };
type DocumentBasis = DocumentInput & ArchiveOption;
type Review = {
  reviewHash: string;
  status: "matched" | "needs_review";
  lender: DocumentBasis;
  appraisal: DocumentBasis & AppraisalInput;
  rows: {
    pnu: string;
    ledgerStatus: "included" | "excluded" | "unlisted" | "duplicate";
    inLender: boolean;
    inAppraisal: boolean;
  }[];
};
type Preview = Review & { previousReviewHash: string | null };
type AppraisalOnlyReview = {
  schemaVersion: "realytics-collateral-review-v1";
  status: "appraisal_only";
  appraisal: DocumentBasis;
  rows: { pnu: string; ledgerStatus: keyof typeof LEDGER_LABEL; inAppraisal: true }[];
  analysisOnly: true;
  reportEligible: false;
};
type Workspace = { documents: ArchiveOption[]; saved: Review | null; isCurrent: boolean | null };
type DocumentDraft = { archiveId: string; location: string; pnus: string };
type AppraisalDraft = DocumentDraft & { valuationDate: string; amount: string };

const EMPTY_DOCUMENT = { archiveId: "", location: "", pnus: "" };
const FIELD = "mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900";
const LEDGER_LABEL = {
  included: "원장 편입",
  excluded: "원장 편입 제외",
  unlisted: "원장에 없음",
  duplicate: "원장 중복",
};

function documentInput(draft: DocumentDraft, label: string): DocumentInput {
  const pnus = draft.pnus.trim().split(/[\s,;]+/);
  if (pnus.some((pnu) => !/^[0-9]{10}[12][0-9]{8}$/.test(pnu))) {
    throw new Error(label + "의 PNU를 19자리 숫자로 입력하세요.");
  }
  if (pnus.length > 1_000) throw new Error(label + "에 PNU를 최대 1,000개 입력할 수 있습니다.");
  if (new Set(pnus).size !== pnus.length) {
    throw new Error(label + "에서 중복된 PNU를 확인하세요.");
  }
  if (!draft.location.trim()) throw new Error(label + "의 원본 위치를 입력하세요.");
  return { archiveId: draft.archiveId, location: draft.location.trim(), pnus };
}

function ArchiveLink({ projectId, source, children }: {
  projectId: string; source: ArchiveOption; children?: ReactNode;
}) {
  return <Link className="font-medium text-indigo-700 underline dark:text-indigo-300"
    target="_blank" rel="noreferrer" href={"/project/" + encodeURIComponent(projectId) + "/documents/review?archiveId=" + encodeURIComponent(source.archiveId)}>
    {children ?? source.fileName}<span className="sr-only"> (새 탭)</span>
  </Link>;
}

function ReviewResult({ projectId, result, title, stale = false }: {
  projectId: string; result: Review | AppraisalOnlyReview; title: string; stale?: boolean;
}) {
  const appraisalOnly = result.status === "appraisal_only";
  const appraised = appraisalOnly ? null : result.appraisal.amountKrw;
  const sources = appraisalOnly
    ? [["감정평가서", result.appraisal]] as const
    : [["대주 담보목록", result.lender], ["감정평가서", result.appraisal]] as const;
  return (
    <section className="space-y-3 rounded-lg border border-slate-200 p-4 dark:border-slate-700" aria-label={title}>
      <div className="flex flex-wrap items-center gap-3">
        <h3 className="font-bold">{title}</h3>
        <span className="rounded-md bg-slate-100 px-2 py-1 text-xs font-semibold dark:bg-slate-800">
          {appraisalOnly ? "감정평가 범위만 확인" : stale ? "다시 대사 필요" : result.status === "matched" ? "담보 필지 일치" : "필지 보완 필요"}
        </span>
      </div>
      {stale ? <p className="text-sm text-amber-800 dark:text-amber-200">
        저장 이후 근거가 변경되었습니다. 최신 자료로 다시 대사하세요.
      </p> : null}
      {appraisalOnly ? <p className="text-sm text-slate-600 dark:text-slate-300">
        이 결과는 감정평가 대상의 화면용 검토입니다. 대주 목록 확인 후 전체 대사를 진행하세요.
      </p> : null}
      <dl className="grid gap-2 text-sm md:grid-cols-2">
        {sources.map(([label, source]) => (
          <div key={label}>
            <dt className="font-semibold">{label}</dt>
            <dd className="break-words text-slate-600 dark:text-slate-300">
              <ArchiveLink projectId={projectId} source={source} />
              {" · "}{source.location}
            </dd>
          </div>
        ))}
        {appraisalOnly ? <div>
          <dt className="font-semibold">대주 담보목록</dt>
          <dd>확인 대기</dd>
        </div> : <><div>
          <dt className="font-semibold">평가 기준일</dt>
          <dd>{result.appraisal.valuationDate}</dd>
        </div>
        <div>
          <dt className="font-semibold">평가서 기재 금액</dt>
          <dd>{appraised == null ? "미입력" : appraised.toLocaleString("ko-KR") + "원"}</dd>
        </div></>}
      </dl>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="필지 대사표">
        <table className="w-full min-w-[29rem] text-left text-sm">
          <thead className="border-b border-slate-200 text-xs text-slate-600 dark:border-slate-700 dark:text-slate-400">
            <tr>
              <th scope="col" className="p-2">PNU</th>
              <th scope="col" className="p-2">토지 원장</th>
              <th scope="col" className="p-2">대주 목록</th>
              <th scope="col" className="p-2">감정평가서</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
            {result.rows.map((row) => (
              <tr key={row.pnu}>
                <th scope="row" className="whitespace-nowrap p-2 font-mono font-medium">{row.pnu}</th>
                <td className="p-2">{LEDGER_LABEL[row.ledgerStatus] ?? "미확인"}</td>
                <td className="p-2">{appraisalOnly ? "확인 대기" : "inLender" in row && row.inLender ? "기재" : "누락"}</td>
                <td className="p-2">{row.inAppraisal ? "기재" : "누락"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function EvidenceFields<T extends DocumentDraft>({ title, documents, value, onChange, children, projectId }: {
  title: string; documents: ArchiveOption[]; value: T; onChange: (value: T) => void; children?: ReactNode; projectId: string;
}) {
  const sourceId = useId();
  const selected = documents.find((document) => document.archiveId === value.archiveId);
  return (
    <fieldset className="min-w-0 space-y-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
      <legend className="px-1 text-sm font-bold">{title}</legend>
      <div className="text-sm">
        <label htmlFor={sourceId} className="block font-medium">{title} 원본</label>
        <select id={sourceId} className={FIELD} required value={value.archiveId}
          onChange={(event) => onChange({ ...value, archiveId: event.target.value })}>
          <option value="">보관 문서 선택</option>
          {documents.map((document) => <option key={document.archiveId} value={document.archiveId}>{document.fileName}</option>)}
        </select>
        {selected ? <p className="mt-2">
          <ArchiveLink projectId={projectId} source={selected}>{title} 열기</ArchiveLink>
        </p> : null}
      </div>
      <label className="block text-sm font-medium">{title} 원본 위치
        <input className={FIELD} required maxLength={200} placeholder="예: 3쪽 담보목록"
          value={value.location} onChange={(event) => onChange({ ...value, location: event.target.value })} />
      </label>
      <label className="block text-sm font-medium">{title} PNU
        <textarea className={FIELD} required rows={3} placeholder="19자리 PNU 한 줄에 하나씩"
          value={value.pnus} onChange={(event) => onChange({ ...value, pnus: event.target.value })} />
      </label>
      {children}
    </fieldset>
  );
}

export function CollateralReviewPanel({ projectId, artifactReview }: { projectId: string; artifactReview?: unknown }) {
  const path = apiBase + "/projects/" + encodeURIComponent(projectId) + "/collateral-review";
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [lender, setLender] = useState<DocumentDraft>(EMPTY_DOCUMENT);
  const [appraisal, setAppraisal] = useState<AppraisalDraft>({ ...EMPTY_DOCUMENT, valuationDate: "", amount: "" });
  const [preview, setPreview] = useState<{ input: ReviewInput; result: Preview } | null>(null);
  const [appraisalPreview, setAppraisalPreview] = useState<AppraisalOnlyReview | null>(null);
  const [mode, setMode] = useState<"full" | "appraisal_only">("full");
  const modeName = useId();
  const [busy, setBusy] = useState<"load" | "preview" | "save" | null>("load");
  const [error, setError] = useState<string | null>(null);
  const [saveNotice, setSaveNotice] = useState(false);

  const load = useCallback(async (signal?: AbortSignal, initial = false) => {
    setBusy("load");
    setError(null);
    try {
      const response = await fetch(path, { headers: authHeaders("web"), cache: "no-store", signal });
      if (!response.ok) throw new Error(await backendErrorMessageForResponse(response, { action: "담보 근거 조회" }));
      const data: Workspace = await response.json();
      if (!Array.isArray(data.documents)) throw new Error("담보 근거 목록을 확인할 수 없습니다.");
      if (signal?.aborted) return;
      setWorkspace(data);
      if (initial && data.saved) {
        const previous = data.saved;
        setLender({ archiveId: previous.lender.archiveId, location: previous.lender.location, pnus: previous.lender.pnus.join("\n") });
        setAppraisal({ archiveId: previous.appraisal.archiveId, location: previous.appraisal.location,
          pnus: previous.appraisal.pnus.join("\n"), valuationDate: previous.appraisal.valuationDate,
          amount: previous.appraisal.amountKrw == null ? "" : String(previous.appraisal.amountKrw) });
      }
    } catch (err) {
      if (!signal?.aborted) setError(err instanceof Error ? err.message : "담보 근거를 조회하지 못했습니다.");
    } finally {
      if (!signal?.aborted) setBusy(null);
    }
  }, [path]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal, true);
    return () => controller.abort();
  }, [load]);

  function clearPreview() {
    setPreview(null);
    setAppraisalPreview(null);
    setSaveNotice(false);
    setError(null);
  }

  async function handlePreview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    clearPreview();
    setBusy("preview");
    try {
      if (mode === "appraisal_only") {
        const selectedAppraisal = documentInput(appraisal, "감정평가서");
        const response = await fetch(path + "/preview", {
          method: "POST", headers: { ...authHeaders("web"), "Content-Type": "application/json" },
          body: JSON.stringify({ mode: "appraisal_only", appraisal: selectedAppraisal }),
        });
        if (!response.ok) throw new Error(await backendErrorMessageForResponse(response, { action: "감정평가 범위 확인" }));
        const result = await response.json() as AppraisalOnlyReview | null;
        if (!result || result.schemaVersion !== "realytics-collateral-review-v1" || result.status !== "appraisal_only"
          || result.analysisOnly !== true || result.reportEligible !== false
          || result.appraisal?.archiveId !== selectedAppraisal.archiveId || result.appraisal.location !== selectedAppraisal.location
          || !result.appraisal.fileName || !Array.isArray(result.appraisal.pnus) || !Array.isArray(result.rows)
          || JSON.stringify([...result.appraisal.pnus].sort()) !== JSON.stringify([...selectedAppraisal.pnus].sort())
          || JSON.stringify(result.rows.map((row) => row.pnu).sort()) !== JSON.stringify([...selectedAppraisal.pnus].sort())
          || result.rows.some((row) => row.inAppraisal !== true || !Object.hasOwn(LEDGER_LABEL, row.ledgerStatus))) {
          throw new Error("요청한 감정평가서의 원본·필지 범위와 서버 응답이 일치하지 않습니다. 다시 확인해 주세요.");
        }
        setAppraisalPreview(result);
        return;
      }
      const amount = appraisal.amount.trim();
      const amountKrw = amount ? Number(amount.replaceAll(",", "")) : undefined;
      if (amountKrw !== undefined && (!/^(?:\d+|\d{1,3}(?:,\d{3})+)$/.test(amount) ||
        !Number.isSafeInteger(amountKrw) || amountKrw <= 0 || amountKrw > 1_000_000_000_000_000)) {
        throw new Error("평가서 기재 금액은 1원 이상 1,000조 원 이하의 정수로 입력하세요.");
      }
      const input = {
        lender: documentInput(lender, "대주 담보목록"),
        appraisal: { ...documentInput(appraisal, "감정평가서"), valuationDate: appraisal.valuationDate,
          ...(amountKrw !== undefined ? { amountKrw } : {}) },
      };
      if (input.lender.archiveId === input.appraisal.archiveId && input.lender.location === input.appraisal.location) {
        throw new Error("대주 담보목록과 감정평가서의 원본 위치를 각각 지정하세요.");
      }
      const response = await fetch(path + "/preview", {
        method: "POST", headers: { ...authHeaders("web"), "Content-Type": "application/json" }, body: JSON.stringify(input),
      });
      if (!response.ok) throw new Error(await backendErrorMessageForResponse(response, { action: "담보 필지 대사" }));
      setPreview({ input, result: await response.json() });
    } catch (err) {
      setError(err instanceof Error ? err.message : "담보 필지를 대사하지 못했습니다.");
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    if (!preview) return;
    setBusy("save");
    setError(null);
    try {
      const response = await fetch(path, {
        method: "PUT", headers: { ...authHeaders("web"), "Content-Type": "application/json" },
        body: JSON.stringify({ ...preview.input, expectedReviewHash: preview.result.reviewHash,
          previousReviewHash: preview.result.previousReviewHash }),
      });
      if (response.status === 409) {
        setPreview(null);
        await load();
        throw new Error("자료가 변경되어 저장되지 않았습니다. 최신 원장으로 미리보기를 다시 실행하세요.");
      }
      if (!response.ok) throw new Error(await backendErrorMessageForResponse(response, { action: "담보 검토 저장" }));
      const saved: Review = await response.json();
      setWorkspace((current) => current ? { ...current, saved, isCurrent: true } : current);
      setPreview(null);
      setSaveNotice(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "담보 검토를 저장하지 못했습니다.");
    } finally {
      setBusy(null);
    }
  }

  const usedReview = artifactReview && typeof artifactReview === "object"
    ? artifactReview as { reviewHash?: unknown; status?: unknown } : null;
  const linkedToPf = workspace?.isCurrent === true && workspace.saved != null
    && usedReview?.reviewHash === workspace.saved.reviewHash && usedReview.status === workspace.saved.status;

  return (
    <section id="collateral-review" className="scroll-mt-6 space-y-4 rounded-lg border border-slate-200 bg-white p-5 dark:border-slate-800 dark:bg-slate-900">
      <div>
        <h2 className="text-lg font-bold">담보 필지 대사</h2>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          대주 담보목록·감정평가서의 대상 필지를 PNU로 토지 원장과 비교합니다. 저장한 전체 대사 결과는 PF 검토용 근거입니다.
        </p>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">대주 목록이 아직 없으면 감정평가 범위만 먼저 확인할 수 있습니다. 대표 필지의 주소 확인은 전체 담보 범위의 확인과 구분합니다.</p>
      </div>
      {busy === "load" ? <p role="status" className="text-sm text-slate-600 dark:text-slate-300">담보 근거를 불러오는 중입니다.</p> : null}
      {error ? <div role="alert" className="rounded-lg bg-rose-50 p-3 text-sm text-rose-800 dark:bg-rose-950/40 dark:text-rose-200">
        {error}
        {!workspace ? <button type="button" className="ml-3 font-semibold underline" onClick={() => void load()}>다시 조회</button> : null}
      </div> : null}
      {saveNotice ? <p role="status" className="text-sm text-emerald-700 dark:text-emerald-300">담보 검토를 저장했습니다.</p> : null}
      {workspace?.saved ? <>
        <ReviewResult projectId={projectId} result={workspace.saved}
          title="저장된 담보 검토" stale={workspace.isCurrent !== true} />
        {workspace.isCurrent === true ? <p className="text-sm text-slate-600 dark:text-slate-300">
          {linkedToPf ? "선택한 PF-Credit 실행에 담보 검토가 연결되었습니다."
            : "이 근거를 반영하려면 PF-Credit Pod를 다시 실행하세요."}
        </p> : null}
      </> : null}
      {workspace && workspace.documents.length === 0 ? <p className="text-sm text-slate-600 dark:text-slate-300">
        보관 문서가 없습니다.{" "}
        <Link href={"/project/" + encodeURIComponent(projectId) + "/input-package"}
          className="font-semibold text-indigo-700 underline dark:text-indigo-300">자료 입력</Link>에서 대주 담보목록과 감정평가서를 추가하세요.
      </p> : null}
      {workspace && workspace.documents.length > 0 ? (
        <details className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
          <summary className="cursor-pointer text-sm font-bold">담보 대사 입력</summary>
          <form className="mt-3 space-y-4" onSubmit={handlePreview}>
            <fieldset disabled={busy !== null} className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
              <legend className="mb-2 font-semibold">확인 범위</legend>
              <label className="flex items-center gap-2">
                <input type="radio" name={modeName} checked={mode === "full"} onChange={() => { clearPreview(); setMode("full"); }} />대주·감정평가 전체 대사
              </label>
              <label className="flex items-center gap-2">
                <input type="radio" name={modeName} checked={mode === "appraisal_only"} onChange={() => { clearPreview(); setMode("appraisal_only"); }} />감정평가 범위만 확인
              </label>
            </fieldset>
            {mode === "appraisal_only" ? <p className="text-sm text-slate-600 dark:text-slate-300">감정평가서에 기재된 지번을 확인한 뒤 대조할 PNU와 원본 위치를 입력하세요. 결과는 화면에서만 확인합니다.</p> : null}
            <fieldset disabled={busy !== null} className="grid min-w-0 gap-3 lg:grid-cols-2">
              {mode === "full" ? <EvidenceFields projectId={projectId} title="대주 담보목록" documents={workspace.documents} value={lender}
                onChange={(value) => { clearPreview(); setLender(value); }} /> : null}
              <EvidenceFields projectId={projectId} title="감정평가서" documents={workspace.documents} value={appraisal}
                onChange={(value) => { clearPreview(); setAppraisal(value); }}>
                {mode === "full" ? <div className="grid gap-3 sm:grid-cols-2">
                  <label className="block text-sm font-medium">평가 기준일
                    <input className={FIELD} required type="date" value={appraisal.valuationDate}
                      onChange={(event) => { clearPreview(); setAppraisal({ ...appraisal, valuationDate: event.target.value }); }} />
                  </label>
                  <label className="block text-sm font-medium">평가서 기재 금액 (원, 선택)
                    <input className={FIELD} inputMode="numeric" value={appraisal.amount}
                      onChange={(event) => { clearPreview(); setAppraisal({ ...appraisal, amount: event.target.value }); }} />
                  </label>
                </div> : null}
              </EvidenceFields>
            </fieldset>
            <button type="submit" disabled={busy !== null}
              className="rounded-lg border border-indigo-200 px-4 py-2 text-sm font-bold text-indigo-700 disabled:opacity-50 dark:border-indigo-800 dark:text-indigo-300">
              {busy === "preview" ? "대사 중…" : mode === "appraisal_only" ? "감정평가 범위 미리보기" : "필지 대사 미리보기"}
            </button>
          </form>
          {appraisalPreview ? <div className="mt-4">
            <ReviewResult projectId={projectId} result={appraisalPreview} title="감정평가 범위 미리보기" />
          </div> : null}
          {preview ? <div className="mt-4 space-y-3">
            <ReviewResult projectId={projectId} result={preview.result} title="담보 대사 미리보기" />
            <button type="button" onClick={() => void save()} disabled={busy !== null}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-bold text-white disabled:opacity-50">
              {busy === "save" ? "저장 중…" : "담보 검토 저장"}
            </button>
          </div> : null}
        </details>
      ) : null}
    </section>
  );
}

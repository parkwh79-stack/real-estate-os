"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Copy, Download, FileText, Loader2, RefreshCw } from "lucide-react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { EmptyState } from "../ui/primitives";
import { MarkdownView } from "../ui/markdown-view";

interface CreditDoc {
  documentType?: string;
  stage?: StageKey;
  markdown?: string;
}
interface CreditDocuments {
  termSheet?: CreditDoc | null;
  termSheetStages?: Partial<Record<StageKey, CreditDoc>> | null;
  icMemo?: CreditDoc | null;
}

type TabKey = "icMemo" | "termSheet";
type StageKey = "main_pf" | "bridge";

const STAGE_LABELS: Record<StageKey, string> = { main_pf: "본PF", bridge: "브릿지론" };
const COMPLETE_PF_STATUSES = new Set(["completed", "completed_with_warnings", "approved"]);

interface CreditRunSummary {
  workflow?: string;
  executionStatus?: string;
  status?: string;
  run_id?: string;
  runId?: string;
}

function selectedTermSheet(docs: CreditDocuments | undefined, stage: StageKey) {
  const staged = docs?.termSheetStages?.[stage];
  if (staged?.stage === stage) return staged;
  return docs?.termSheet?.stage === stage ? docs.termSheet : null;
}

/**
 * Surfaces the lender-facing credit documents (Term Sheet, IC Memo) generated
 * during the report's PF review run, or the latest archived PF review if unbound.
 * Read-only preview with copy-to-clipboard;
 * the documents are deterministic restatements of the run's artifacts.
 */
export function CreditDocumentsPanel({ projectId, reportRunId }: { projectId: string; reportRunId?: string | null }) {
  const [loaded, setLoaded] = useState<{
    projectId: string; reportRunId?: string | null; runId: string; docs: CreditDocuments;
  } | null>(null);
  const current = loaded?.projectId === projectId && loaded.reportRunId === reportRunId ? loaded : null;
  const docs = current?.docs;
  const runId = current?.runId;
  const requestRef = useRef<AbortController | null>(null);
  const [tab, setTab] = useState<TabKey>("icMemo");
  const [stageSel, setStageSel] = useState<StageKey>("main_pf");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [downloading, setDownloading] = useState<string | null>(null);

  const load = useCallback(async () => {
    requestRef.current?.abort();
    const controller = new AbortController();
    requestRef.current = controller;
    const { signal } = controller;
    const options = { cache: "no-store" as const, headers: authHeaders("web"), signal };
    setLoading(true);
    setError(null);
    try {
      let runIds = reportRunId ? [reportRunId] : [];
      if (!reportRunId) {
        const listRes = await fetch(`${apiBase}/projects/${projectId}/orchestrations`, options);
        if (!listRes.ok) throw new Error(`심사 목록을 불러오지 못했습니다. (${listRes.status})`);
        const listBody = await listRes.json();
        const runs: CreditRunSummary[] = Array.isArray(listBody) ? listBody : (listBody.runs ?? listBody.orchestrations ?? []);
        runIds = runs.flatMap((run) => {
          const runId = run.run_id ?? run.runId;
          return run.workflow === "pf-review" && runId
              && COMPLETE_PF_STATUSES.has(run.executionStatus ?? run.status ?? "") ? [runId] : [];
        });
      }
      for (const candidateRunId of runIds) {
        const response = await fetch(
          `${apiBase}/projects/${projectId}/orchestrations/${candidateRunId}/credit-documents`, options,
        );
        if (response.status === 404) continue;
        if (!response.ok) throw new Error(`여신 문서를 불러오지 못했습니다. (${response.status})`);
        const body: CreditDocuments = await response.json();
        if (signal.aborted) return;
        if (!selectedTermSheet(body, "main_pf") && selectedTermSheet(body, "bridge")) setStageSel("bridge");
        else setStageSel("main_pf");
        setLoaded({ projectId, reportRunId, runId: candidateRunId, docs: body });
        return;
      }
      if (!signal.aborted) setLoaded(null);
    } catch (err) {
      if (!signal.aborted) {
        setLoaded(null);
        setError(err instanceof Error ? err.message : "여신 문서를 불러오지 못했습니다.");
      }
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }, [projectId, reportRunId]);

  useEffect(() => {
    void load();
    return () => requestRef.current?.abort();
  }, [load]);

  const termSheetDoc = selectedTermSheet(docs, stageSel);
  const active = tab === "icMemo" ? docs?.icMemo : termSheetDoc;
  const markdown = active?.markdown ?? "";

  const copy = async () => {
    if (!markdown) return;
    try {
      await navigator.clipboard.writeText(markdown);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setError("클립보드 복사에 실패했습니다.");
    }
  };

  const download = async (format: "pdf" | "docx") => {
    if (!runId || !markdown || loading) return;
    const documentSlug = tab === "icMemo" ? "ic-memo" : "term-sheet";
    const stageParam = tab === "termSheet" ? `&stage=${stageSel}` : "";
    setDownloading(format);
    setError(null);
    try {
      const res = await fetch(
        `${apiBase}/projects/${projectId}/orchestrations/${runId}/credit-documents/${documentSlug}/export?format=${format}${stageParam}`,
        { cache: "no-store", headers: authHeaders("web") },
      );
      if (!res.ok) {
        if (res.status === 403) throw new Error("이 문서를 다운로드할 권한이 없습니다.");
        if (res.status === 404) throw new Error("이 심사 실행의 초안이 없습니다. 새로고침 후 다시 확인하세요.");
        throw new Error(`다운로드에 실패했습니다. (${res.status})`);
      }
      const blob = await res.blob();
      const disposition = res.headers.get("Content-Disposition") || "";
      const match = disposition.match(/filename="?([^"]+)"?/);
      const fileName = match?.[1] ?? `${documentSlug}.${format}`;
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = fileName;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "다운로드에 실패했습니다.");
    } finally {
      setDownloading(null);
    }
  };

  return (
    <section aria-label="여신 문서" className="rounded-lg border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700 dark:bg-emerald-900/40 dark:text-emerald-200">
            <FileText className="h-5 w-5" />
          </div>
          <div>
            <p className="font-black text-slate-950 dark:text-white">여신 문서 (Term Sheet · IC Memo)</p>
            <p className="text-xs font-semibold text-slate-500">
              {reportRunId ? "선택한 보고서의 PF 심사 실행 기준 · 초안" : "최근 저장된 PF 심사 실행 기준 · 초안"}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          disabled={loading}
          className="inline-flex h-9 items-center gap-2 rounded-lg border border-slate-200 px-3 text-xs font-bold text-slate-700 disabled:opacity-40 dark:border-slate-700 dark:text-slate-200"
        >
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
          새로고침
        </button>
      </div>

      {error ? <p className="mt-3 text-sm font-bold text-rose-600 dark:text-rose-300">{error}</p> : null}

      {!docs && !loading && !error ? (
        <div className="mt-4">
          <EmptyState
            title="생성된 여신 문서가 없습니다"
            body={reportRunId ? "이 보고서에 연결된 PF 심사 실행의 여신 문서 초안이 없습니다."
              : "통합심사(PF 심사)를 실행하면 거래조건서와 여신심사보고서 초안이 여기에 생성됩니다."}
          />
        </div>
      ) : null}

      {docs ? (
        <div className="mt-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex rounded-lg border border-slate-200 p-1 dark:border-slate-700">
              <button
                type="button"
                onClick={() => setTab("icMemo")}
                className={`rounded-md px-3 py-1 text-xs font-bold ${tab === "icMemo" ? "bg-emerald-600 text-white" : "text-slate-600 dark:text-slate-300"}`}
              >
                여신심사보고서
              </button>
              <button
                type="button"
                onClick={() => setTab("termSheet")}
                className={`rounded-md px-3 py-1 text-xs font-bold ${tab === "termSheet" ? "bg-emerald-600 text-white" : "text-slate-600 dark:text-slate-300"}`}
              >
                거래조건서
              </button>
            </div>
            {tab === "termSheet" ? (
              <div className="inline-flex rounded-lg border border-slate-200 p-1 dark:border-slate-700">
                {(Object.keys(STAGE_LABELS) as StageKey[]).map((key) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setStageSel(key)}
                    aria-pressed={stageSel === key}
                    className={`rounded-md px-3 py-1 text-xs font-bold ${stageSel === key ? "bg-indigo-600 text-white" : "text-slate-600 dark:text-slate-300"}`}
                  >
                    {STAGE_LABELS[key]}
                  </button>
                ))}
              </div>
            ) : null}
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => void copy()}
                disabled={!markdown}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 px-3 text-xs font-bold text-slate-700 disabled:opacity-40 dark:border-slate-700 dark:text-slate-200"
              >
                <Copy className="h-3.5 w-3.5" />
                {copied ? "복사됨" : "복사"}
              </button>
              <button
                type="button"
                onClick={() => void download("pdf")}
                disabled={!markdown || loading || downloading !== null}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 px-3 text-xs font-bold text-slate-700 disabled:opacity-40 dark:border-slate-700 dark:text-slate-200"
              >
                {downloading === "pdf" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                PDF
              </button>
              <button
                type="button"
                onClick={() => void download("docx")}
                disabled={!markdown || loading || downloading !== null}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-slate-200 px-3 text-xs font-bold text-slate-700 disabled:opacity-40 dark:border-slate-700 dark:text-slate-200"
              >
                {downloading === "docx" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
                DOCX
              </button>
            </div>
          </div>

          <div className="mt-3 max-h-[28rem] overflow-auto rounded-lg bg-slate-50 p-4 dark:bg-slate-950/40">
            {markdown ? <MarkdownView markdown={markdown} /> : (
              <p className="text-sm text-slate-500">
                {tab === "termSheet" ? `이 심사 실행에 ${STAGE_LABELS[stageSel]} 거래조건서 초안이 없습니다.` : "이 심사 실행에 여신심사보고서 초안이 없습니다."}
              </p>
            )}
          </div>
        </div>
      ) : null}
    </section>
  );
}

import { useEffect, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { Download, FileCheck2, Loader2, RefreshCw } from "lucide-react";
import { apiBase, authHeaders } from "../../../../lib/auth-client";
import { backendErrorMessage, parseBackendErrorResponse } from "../../../../lib/backend-error";

const statuses = {
  not_prepared: "검토용 PDF 준비 전",
  reference_required: "PDF 기준 검토 필요",
  verified: "PDF 검증 완료",
  published: "공식 PDF 발행 완료",
  legacy_published: "기존 발행본",
  unavailable: "PDF 검증 상태 확인 불가",
  not_applicable: "PDF 발행 대상 아님",
} as const;

export type PublicationPdfState = {
  status: keyof typeof statuses;
  exportId?: string;
  pdfSha256?: string;
  pageCount?: number;
  approvalReadinessPass?: boolean;
  message?: string;
};

type PdfAction = "refresh" | "prepare" | "download" | "review";
type PdfReview = { exportId: string; pdfSha256: string; reason: string; reviewedAllPages: true };
type RequestScope = { key: string; controller: AbortController; busy: boolean };
type PdfRequestResult = {
  key: string;
  data?: PublicationPdfState;
  action?: PdfAction;
  error?: string;
  downloaded?: string;
};

export async function publicationRequestError(response: Response, action: string): Promise<string> {
  const error = await parseBackendErrorResponse(response);
  if (error.error === "step_up_required") {
    return "계정 설정의 다중요소 인증에서 추가 인증을 완료한 뒤 다시 시도해 주세요.";
  }
  if (error.status === 403 && error.error?.includes("human")) {
    return "검토 권한을 가진 사용자 계정으로 로그인해 주세요.";
  }
  return backendErrorMessage(error, { action });
}

async function readPublicationPdfState(response: Response, action: string): Promise<PublicationPdfState> {
  if (!response.ok) throw new Error(await publicationRequestError(response, action));
  const data = (await response.json()) as PublicationPdfState | null;
  if (!data || !Object.hasOwn(statuses, data.status)) {
    throw new Error("서버의 PDF 검증 응답을 확인할 수 없습니다.");
  }
  return data;
}

function artifactKey(data?: PublicationPdfState) {
  return data?.exportId && data.pdfSha256 ? JSON.stringify([data.exportId, data.pdfSha256]) : undefined;
}

export function usePublicationPdf(projectId: string, reportId: string | null, revision: number, reportStatus?: string) {
  const reportUrl = reportId ? `${apiBase}/projects/${encodeURIComponent(projectId)}/reports/${encodeURIComponent(reportId)}` : null;
  const endpoint = reportUrl ? `${reportUrl}/publication-pdf` : null;
  const key = endpoint ? `${endpoint}#${revision}:${reportStatus ?? ""}` : "";
  const active = useRef<RequestScope | null>(null);
  const [result, setResult] = useState<PdfRequestResult | null>(null);
  const current = result?.key === key ? result : null;

  useEffect(() => {
    if (!endpoint) return;
    const controller = new AbortController();
    const request = { key, controller, busy: true };
    active.current = request;
    void (async () => {
      try {
        const response = await fetch(endpoint, { cache: "no-store", headers: authHeaders("web"), signal: controller.signal });
        const data = await readPublicationPdfState(response, "PDF 상태 조회");
        if (!controller.signal.aborted) setResult({ key, data });
      } catch (error) {
        if (!controller.signal.aborted) setResult({
          key,
          error: error instanceof Error ? error.message : "PDF 상태를 불러오지 못했습니다.",
        });
      } finally {
        request.busy = false;
      }
    })();
    return () => controller.abort();
  }, [endpoint, key]);

  async function perform(action: PdfAction, review?: PdfReview) {
    const request = active.current;
    if (!request || request.key !== key || !endpoint || !reportUrl || request.busy || request.controller.signal.aborted) return;
    const signal = request.controller.signal;
    const data = current?.data;
    const downloaded = current?.downloaded;
    request.busy = true;
    setResult({ key, data, downloaded, action });
    try {
      if (action === "download") {
        const fileKey = artifactKey(data);
        if (!data?.exportId || !data.pdfSha256 || !fileKey) throw new Error("검증 대상 PDF의 저장 정보를 확인할 수 없습니다.");
        const response = await fetch(`${reportUrl}/exports/${encodeURIComponent(data.exportId)}/download`, {
          cache: "no-store", headers: authHeaders("web"), signal,
        });
        if (!response.ok) throw new Error(await publicationRequestError(response, "PDF 다운로드"));
        const blob = await response.blob();
        if (signal.aborted) return;
        if (blob.type !== "application/pdf") throw new Error("서버에서 PDF 파일을 받지 못했습니다.");
        const hash = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
        const hex = Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, "0")).join("");
        if (data.pdfSha256.replace(/^sha256:/, "").toLowerCase() !== hex) {
          throw new Error("다운로드한 PDF의 검증값이 일치하지 않습니다. 상태를 다시 확인해 주세요.");
        }
        if (signal.aborted) return;
        const url = URL.createObjectURL(blob);
        try {
          const link = document.createElement("a");
          link.href = url;
          link.download = data.status === "published" ? "PF-심사보고서-발행본.pdf" : "PF-심사보고서-검토용.pdf";
          document.body.appendChild(link);
          link.click();
          link.remove();
        } finally {
          URL.revokeObjectURL(url);
        }
        setResult({ key, data, downloaded: fileKey });
        return;
      }

      const response = await fetch(action === "review" ? `${endpoint}/review` : endpoint, {
        method: action === "refresh" ? "GET" : "POST",
        headers: { ...authHeaders("web"), ...(review ? { "Content-Type": "application/json" } : {}) },
        body: review ? JSON.stringify(review) : undefined,
        cache: "no-store",
        signal,
      });
      const next = await readPublicationPdfState(response, "PDF 검증");
      if (!signal.aborted) setResult({ key, data: next, downloaded: downloaded === artifactKey(next) ? downloaded : undefined });
    } catch (error) {
      if (!signal.aborted) setResult({
        key,
        data: action === "refresh" ? undefined : data,
        downloaded,
        error: error instanceof Error ? error.message : "PDF 작업에 실패했습니다.",
      });
    } finally {
      request.busy = false;
    }
  }

  return { data: current?.data, result: current, perform };
}

const control = "inline-flex min-h-9 items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-xs font-semibold text-slate-800 disabled:opacity-50 dark:border-slate-700 dark:text-slate-200";

export function PublicationPdfPanel({
  pdf, disabled,
}: { pdf: ReturnType<typeof usePublicationPdf>; disabled: boolean }) {
  const { data, result, perform } = pdf;
  const busy = !result || Boolean(result.action);
  const locked = disabled || busy;
  const key = artifactKey(data);
  return <section aria-label="발행 PDF 검증" aria-busy={busy} className="mt-3 rounded-lg border border-slate-200 p-4 dark:border-slate-700">
    <h4 className="text-xs font-bold text-slate-500">발행 PDF 검증</h4>
    <p className="mt-1 text-sm font-semibold text-slate-900 dark:text-white" role="status">
      {data ? statuses[data.status] : result?.error ? statuses.unavailable : "PDF 검증 확인 중"}
    </p>
    {data?.message ? <p className="mt-1 text-xs leading-5 text-slate-600 dark:text-slate-300">{data.message}</p> : null}
    {data?.status === "legacy_published" ? <p className="mt-1 text-xs leading-5 text-slate-500">이 버전의 발행 이력은 조회할 수 있습니다. 저장된 검증 PDF는 확인되지 않습니다.</p> : null}
    {data?.pageCount || data?.pdfSha256 ? <dl className="mt-2 space-y-1 text-xs text-slate-600 dark:text-slate-300">
      {data.pageCount ? <div className="flex gap-2"><dt>분량</dt><dd>{data.pageCount}쪽</dd></div> : null}
      {data.pdfSha256 ? <div className="flex min-w-0 flex-wrap gap-x-2"><dt>파일 검증값</dt><dd className="min-w-0 break-all font-mono">{data.pdfSha256}</dd></div> : null}
    </dl> : null}
    {result?.error ? <div className="mt-2 text-xs font-semibold leading-5 text-rose-700 dark:text-rose-300" role="alert">
      <p>{result.error}</p>
      {result.error.includes("다중요소 인증") ? <Link href="/settings" className="underline">계정 보안 설정</Link> : null}
    </div> : null}
    <div className="mt-3 flex flex-wrap gap-2">
      <button type="button" className={control} disabled={locked} onClick={() => void perform("refresh")}>
        {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />} PDF 상태 새로고침
      </button>
      {data?.status === "not_prepared" ? <button type="button" className={control} disabled={locked} onClick={() => void perform("prepare")}>
        <FileCheck2 className="h-4 w-4" /> 검토용 PDF 준비
      </button> : null}
      {key ? <button type="button" className={control} disabled={locked} onClick={() => void perform("download")}>
        <Download className="h-4 w-4" /> {data?.status === "published" ? "공식 PDF 다운로드" : "검토용 PDF 다운로드"}
      </button> : null}
    </div>
    {data?.status === "reference_required" && data.exportId && data.pdfSha256 && key
      ? <PublicationPdfReview key={key} exportId={data.exportId} pdfSha256={data.pdfSha256}
        downloaded={result?.downloaded === key} locked={locked} review={(input) => void perform("review", input)} />
      : null}
  </section>;
}

function PublicationPdfReview({
  exportId, pdfSha256, downloaded, locked, review,
}: { exportId: string; pdfSha256: string; downloaded: boolean; locked: boolean; review: (input: PdfReview) => void }) {
  const [reason, setReason] = useState("");
  const [reviewedAll, setReviewedAll] = useState(false);
  const canReview = downloaded && reviewedAll && Boolean(reason.trim()) && !locked;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (canReview) review({ exportId, pdfSha256, reviewedAllPages: true, reason: reason.trim() });
  }

  return <form className="mt-3 space-y-2 border-t border-slate-200 pt-3 text-xs dark:border-slate-700" onSubmit={submit}>
    <p className="leading-5 text-slate-600 dark:text-slate-300">다운로드한 PDF의 모든 페이지에서 가독성, 잘림, 표와 결재란을 확인한 뒤 검토 결과를 기록하세요.</p>
    <label className="flex items-center gap-2 font-semibold">
      <input type="checkbox" checked={reviewedAll} disabled={!downloaded || locked} onChange={(event) => setReviewedAll(event.target.checked)} />
      PDF의 모든 페이지를 검토했습니다
    </label>
    <label className="block font-semibold">
      PDF 검토 사유
      <textarea className="mt-1 block w-full rounded-lg border border-slate-200 bg-white px-2 py-2 dark:border-slate-700 dark:bg-slate-950"
        value={reason} onChange={(event) => setReason(event.target.value)} rows={2} maxLength={1000} disabled={!downloaded || locked} />
    </label>
    <button className={control} type="submit" disabled={!canReview}>PDF 검토 완료 기록</button>
  </form>;
}

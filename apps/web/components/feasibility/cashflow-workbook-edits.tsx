"use client";

import Link from "next/link";
import { useState } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { projectWorkspaceHref } from "../../lib/project-navigation";

type ExcelChange = {
  label: string;
  period: string | null;
  cell: string;
  beforeWon: number;
  afterWon: number;
};

type ExcelPreview = {
  baseCalculationRunId: string;
  previewHash: string;
  changeCount: number;
  changes: ExcelChange[];
  summary: { totalRevenue: number; totalProjectCost: number; maxMinus: number; endingCash: number };
};

const formatWon = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });

export function CashflowWorkbookEdits({ projectId, track }: { projectId: string; track?: string | null }) {
  const [file, setFile] = useState<File>();
  const [preview, setPreview] = useState<ExcelPreview>();
  const [runId, setRunId] = useState<string>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const cashflowUrl = (id: string) => {
    const url = projectWorkspaceHref(projectId, "cashflow", track);
    return url + (url.includes("?") ? "&" : "?") + "calculationRunId=" + encodeURIComponent(id);
  };

  async function submit(action: "preview" | "apply") {
    if (!file || busy || (action === "apply" && !preview?.changeCount)) return;
    setError("");
    setBusy(true);
    const body = new FormData();
    body.set("file", file);
    if (action === "apply" && preview) body.set("expectedPreviewHash", preview.previewHash);
    try {
      const response = await fetch(apiBase + "/projects/" + encodeURIComponent(projectId) + "/cashflow-workbook-edits/" + action,
        { method: "POST", body, headers: authHeaders(), cache: "no-store" });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = typeof payload.detail === "string" ? payload.detail : response.status === 403
          ? "이 프로젝트에 가정 변경 권한이 필요합니다." : "편집용 Excel을 확인하고 다시 시도해 주세요.";
        throw Error(detail);
      }
      if (action === "apply") {
        if (typeof payload.calculationRunId !== "string") throw Error("저장된 계산을 확인할 수 없습니다.");
        setRunId(payload.calculationRunId);
      } else {
        setPreview(payload);
      }
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Excel 검토 중 오류가 발생했습니다.");
    } finally {
      setBusy(false);
    }
  }

  return <details className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-800">
    <summary className="cursor-pointer font-bold">Excel에서 수정한 금액 반영</summary>
    <p className="mt-2 text-slate-600">보관 원본을 재현한 계산에서 받은 편집용 Excel을 선택하세요. 월별 수금·지급·조달과 기초 잔액 변경을 확인하고 새 분석 계산을 저장할 수 있습니다.</p>
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <input aria-label="수정한 사업수지 Excel" type="file" accept=".xlsx" disabled={busy} onChange={(event) => {
        const selected = event.target.files?.[0];
        setPreview(undefined);
        setRunId(undefined);
        setError(selected && selected.size > 3 * 1024 * 1024 ? "편집용 Excel은 3MB 이하여야 합니다." : "");
        setFile(selected && selected.size <= 3 * 1024 * 1024 ? selected : undefined);
      }} />
      <button type="button" disabled={!file || busy} onClick={() => void submit("preview")}
        className="rounded-lg bg-indigo-700 px-3 py-2 font-bold text-white disabled:opacity-50">변경 금액 확인</button>
    </div>
    {busy ? <p role="status" className="mt-2">서버에서 변경 내용을 확인하는 중입니다.</p> : null}
    {error ? <p role="alert" className="mt-2 text-red-700">{error}</p> : null}
    {preview && !preview.changeCount ? <p className="mt-3 text-slate-600">기준 계산과 동일해 적용할 변경이 없습니다.</p> : null}
    {preview?.changeCount ? <div className="mt-4 space-y-3">
      <div className="flex flex-wrap gap-3">
        <p className="font-bold">변경 {formatWon.format(preview.changeCount)}건</p>
        <Link href={cashflowUrl(preview.baseCalculationRunId)} className="text-indigo-700 underline">기준 계산 열기</Link>
        <p>변경 후 조달 전 최대 부족액 {formatWon.format(Math.abs(preview.summary.maxMinus))}원</p>
        <p>기말 잔액 {formatWon.format(preview.summary.endingCash)}원</p>
      </div>
      <div className="max-h-80 overflow-auto" tabIndex={0} aria-label="변경한 금액 목록">
        <table className="w-full text-left">
          <thead className="bg-slate-100"><tr>{["기간", "항목", "Excel 위치", "기준 금액(원)", "수정 금액(원)"].map((title) =>
            <th key={title} scope="col" className="px-2 py-2">{title}</th>)}</tr></thead>
          <tbody>{preview.changes.map((change) => <tr key={change.cell} className="border-b border-slate-100">
            <td className="px-2 py-2">{change.period ?? "기초"}</td>
            <td className="px-2 py-2">{change.label}</td>
            <td className="px-2 py-2">{change.cell}</td>
            <td className="px-2 py-2 tabular-nums">{formatWon.format(change.beforeWon)}</td>
            <td className="px-2 py-2 font-semibold tabular-nums">{formatWon.format(change.afterWon)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {runId ? <div role="status" className="flex flex-wrap gap-3">
        <span>새 분석 계산을 저장했습니다.</span>
        <Link href={cashflowUrl(runId)} className="font-bold text-indigo-700 underline">저장 계산 열기</Link>
        <Link href={projectWorkspaceHref(projectId, "report", track)} className="font-bold text-indigo-700 underline">PF 보고서에서 계산 선택</Link>
      </div> : <button type="button" disabled={busy} onClick={() => void submit("apply")}
        className="rounded-lg bg-indigo-700 px-4 py-2 font-bold text-white disabled:opacity-50">새 분석 계산으로 저장</button>}
    </div> : null}
  </details>;
}

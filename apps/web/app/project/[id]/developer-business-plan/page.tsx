"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "next/navigation";
import { ArrowLeft, Download, FileText, Save } from "lucide-react";
import { apiBase, authHeaders } from "../../../../lib/auth-client";
import { ProjectWorkspaceLink } from "../../../../components/layout/project-workspace-link";
import { PublicPolicyScenarios } from "../../../../components/feasibility/public-policy-scenarios";

type Calculation = {
  calculationRunId: string;
  inputHash: string;
  resultHash: string;
  label: string;
  analysisOnly: boolean;
  period: { baseMonth: string | null; rowCount: number };
  metrics: Record<string, number | null>;
};
type SavedDraft = {
  title: string;
  sections: Record<string, string>;
  calculationBasis: Calculation | null;
  revision: number;
  revisionHash: string;
};
type Workspace = {
  draft: SavedDraft | null;
  defaultTitle: string;
  sections: Record<string, string>;
  financialFields: Record<string, string>;
  notice: string;
  calculationChoices: Calculation[];
  archiveChoices: Array<{ archiveId: string; fileName: string }>;
};

const won = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });

async function readResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : "사업계획서를 처리하지 못했습니다. 다시 확인해 주세요.");
  }
  return response.json() as Promise<T>;
}

export default function DeveloperBusinessPlanPage() {
  const { id } = useParams<{ id: string }>();
  const endpoint = apiBase + "/projects/" + encodeURIComponent(id) + "/developer-business-plan";
  const [workspace, setWorkspace] = useState<Workspace | null>(null);
  const [draft, setDraft] = useState<SavedDraft | null>(null);
  const [title, setTitle] = useState("");
  const [sections, setSections] = useState<Record<string, string>>({});
  const [basisId, setBasisId] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError("");
    try {
      const data = await readResponse<Workspace>(await fetch(endpoint, { headers: authHeaders(), cache: "no-store", signal }));
      if (signal?.aborted) return;
      setWorkspace(data);
      setDraft(data.draft);
      setTitle(data.draft?.title ?? data.defaultTitle);
      setSections(data.draft?.sections ?? {});
      setBasisId(data.draft?.calculationBasis?.calculationRunId ?? "");
      setMessage("");
    } catch (cause) {
      if (!signal?.aborted) setError(cause instanceof Error ? cause.message : "사업계획서를 불러오지 못했습니다.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [endpoint]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const choices = new Map(workspace?.calculationChoices.map((choice) => [choice.calculationRunId, choice]));
  if (draft?.calculationBasis && !choices.has(draft.calculationBasis.calculationRunId)) {
    choices.set(draft.calculationBasis.calculationRunId, draft.calculationBasis);
  }
  const selected = choices.get(basisId);
  const dirty = !draft || title !== draft.title || basisId !== (draft.calculationBasis?.calculationRunId ?? "")
    || Object.keys(workspace?.sections ?? {}).some((key) => (sections[key] ?? "") !== (draft.sections[key] ?? ""));

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    setMessage("");
    try {
      const saved = await readResponse<SavedDraft>(await fetch(endpoint, {
        method: "PUT",
        headers: { ...authHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({
          expectedRevisionHash: draft?.revisionHash ?? null,
          title,
          sections,
          calculationBasis: selected ? {
            calculationRunId: selected.calculationRunId,
            inputHash: selected.inputHash,
            resultHash: selected.resultHash,
          } : null,
        }),
      }));
      setDraft(saved);
      setTitle(saved.title);
      setSections(saved.sections);
      setBasisId(saved.calculationBasis?.calculationRunId ?? "");
      setMessage("사업계획서를 저장했습니다.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "사업계획서를 저장하지 못했습니다.");
    } finally {
      setSaving(false);
    }
  }

  const fieldClass = "mt-2 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus-visible:outline-2 focus-visible:outline-blue-600";

  return (
    <main className="mx-auto max-w-6xl space-y-5 px-4 py-6 sm:px-6">
      <ProjectWorkspaceLink className="inline-flex items-center gap-2 text-sm font-semibold text-slate-600 hover:text-blue-700"
        projectId={id} path="feasibility"><ArrowLeft className="size-4" /> 사업성</ProjectWorkspaceLink>
      <header className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
        <h1 className="flex items-center gap-3 text-2xl font-bold text-slate-950"><FileText className="size-6 text-blue-700" /> 시행사 사업계획서</h1>
        <p className="mt-2 text-sm text-slate-600">{workspace?.notice ?? "사업계획을 작성하고 저장한 사업수지를 연결하세요."}</p>
      </header>
      {loading && <p role="status" className="text-sm text-slate-600">사업계획서를 불러오는 중입니다.</p>}
      {error && <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-900">
        <p>{error}</p>
        <button type="button" className="font-semibold underline" disabled={loading || saving} onClick={() => void load()}>저장본 다시 열기</button>
      </div>}
      {message && <p role="status" className="rounded-xl bg-emerald-50 p-3 text-sm text-emerald-900">{message}</p>}
      {workspace && !loading && (
        <form onSubmit={save}>
          <fieldset disabled={saving} className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_21rem]">
            <section className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-6">
              <label className="block text-sm font-semibold text-slate-900">문서 제목
                <input className={fieldClass} value={title} required maxLength={160} onChange={(event) => setTitle(event.target.value)} />
              </label>
              {Object.entries(workspace.sections).map(([key, label]) => (
                <label key={key} className="block text-sm font-semibold text-slate-900">{label}
                  <textarea className={fieldClass} rows={4} maxLength={4500} value={sections[key] ?? ""}
                    onChange={(event) => setSections({ ...sections, [key]: event.target.value })} />
                </label>
              ))}
            </section>
            <aside className="h-fit space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
              <label className="block text-sm font-semibold text-slate-900">연결할 사업수지 계산
                <select className={fieldClass} value={basisId} onChange={(event) => setBasisId(event.target.value)}>
                  <option value="">계산 없이 작성</option>
                  {[...choices.values()].map((choice) => <option key={choice.calculationRunId} value={choice.calculationRunId}>
                    {choice.label} · {choice.period.rowCount}기간{choice.analysisOnly ? " · 분석용" : ""}
                  </option>)}
                </select>
              </label>
              {selected && (
                <dl className="space-y-2 rounded-xl bg-slate-50 p-3 text-sm">
                  <div className="flex justify-between gap-2"><dt>기준월</dt><dd>{selected.period.baseMonth ?? "미확인"}</dd></div>
                  {Object.entries(workspace.financialFields).map(([key, label]) => (
                    <div key={key} className="flex justify-between gap-2"><dt>{label}</dt>
                      <dd className="font-semibold tabular-nums">{selected.metrics[key] == null ? "미확인" : won.format(selected.metrics[key]) + "원"}</dd>
                    </div>
                  ))}
                </dl>
              )}
              <div className="flex flex-wrap gap-2">
                <button type="submit" disabled={!dirty || saving}
                  className="inline-flex items-center gap-2 rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50">
                  <Save className="size-4" /> {saving ? "저장 중" : "계획서 저장"}
                </button>
                {draft && !dirty && <a href={endpoint + "/docx?revision_hash=" + encodeURIComponent(draft.revisionHash)}
                  className="inline-flex items-center gap-2 rounded-lg border border-slate-300 px-3 py-2 text-sm font-semibold text-slate-900 hover:bg-slate-100">
                  <Download className="size-4" /> Word 다운로드</a>}
              </div>
              {draft && <p className="text-xs font-medium text-slate-600">저장본 {draft.revision}차{dirty ? " · 수정 사항 저장 필요" : ""}</p>}
            </aside>
          </fieldset>
        </form>
      )}
      {workspace && !loading && <PublicPolicyScenarios key={selected?.calculationRunId ?? "no-basis"}
        projectId={id} basis={selected} sources={workspace.archiveChoices} />}
    </main>
  );
}

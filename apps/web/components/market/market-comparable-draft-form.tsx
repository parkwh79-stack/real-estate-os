"use client";

import { useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { apiBase, authHeaders } from "../../lib/auth-client";

const PRICE_TYPES = {
  developer_proposal: "시행사 제안가",
  sales_agent_proposal: "분양 주관사 제안가",
  presale_contract: "분양 계약가",
  official_presale_offer: "모집공고 공급가",
  resale: "기존 매매 실거래",
} as const;

const PRODUCTS = {
  apartment: "아파트",
  urban_residential: "도시형 생활주택",
  officetel_residential: "주거용 오피스텔",
  officetel_office: "업무용 오피스텔",
  commercial_retail: "상업시설",
  knowledge_industry_center: "지식산업센터",
  section_office: "섹션오피스",
  serviced_residence: "생활숙박시설",
} as const;

const AREAS = {
  exclusive: "전용면적",
  supply: "공급면적",
  contract: "계약면적",
  gross: "연면적",
} as const;

const fieldClass = "mt-1 h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm dark:border-slate-700 dark:bg-slate-950";

type Archive = { archiveId: string; name: string; isPdf: boolean };
type Locator = { pageNumber: number } | { sheetName: string; cellReference: string };
type Draft = {
  name: string;
  sourceName: string;
  sourceDocument: { archiveId: string };
  sourceLocator: Locator;
  priceType: keyof typeof PRICE_TYPES;
  comparableCategory?: "transaction" | "presale";
  dataProvider?: "developer" | "sales_agent";
  dealKind?: "trade";
  productType: keyof typeof PRODUCTS;
  areaBasis: keyof typeof AREAS;
  areaSqm: number;
  pricePerPy: number;
  baseDate: string;
  distanceM?: number;
  priceIncludesVat?: boolean;
  includedItems?: string[];
};

function archiveDocuments(value: unknown): Archive[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const id = item?.archiveId;
    const name = item?.originalFileName ?? item?.fileName;
    if (typeof id !== "string" || !/^[a-f0-9]{64}$/i.test(id) || typeof name !== "string"
      || !/\.(pdf|xlsx|xls)$/i.test(name)) return [];
    return [{ archiveId: id, name, isPdf: /\.pdf$/i.test(name) }];
  });
}

function raw(fields: FormData, key: string) {
  return String(fields.get(key) ?? "").trim();
}

function decimal(fields: FormData, key: string, minimum: number) {
  const value = raw(fields, key);
  const number = Number(value);
  if (!value || !Number.isFinite(number) || number < minimum) {
    throw new Error("가격·면적·거리의 숫자를 확인하세요.");
  }
  return number;
}

function selected<T extends Record<string, string>>(fields: FormData, key: string, options: T): keyof T {
  const value = raw(fields, key);
  if (!Object.hasOwn(options, value)) throw new Error("가격 유형, 상품과 면적 기준을 선택하세요.");
  return value;
}

function proposalProvider(type: string) {
  if (type === "developer_proposal") return "developer" as const;
  if (type === "sales_agent_proposal") return "sales_agent" as const;
  return null;
}

function readDraft(fields: FormData, archive: Archive): Draft {
  const name = raw(fields, "name");
  const baseDate = raw(fields, "baseDate");
  if (!name || !/^\d{4}-\d{2}-\d{2}$/.test(baseDate)) throw new Error("비교사례 이름과 가격 기준일을 확인하세요.");
  const page = raw(fields, "pageNumber");
  const sheetName = raw(fields, "sheetName");
  const cellReference = raw(fields, "cellReference").toUpperCase();
  if ((archive.isPdf && !/^[1-9]\d{0,5}$/.test(page))
    || (!archive.isPdf && (!sheetName || !/^[A-Z]{1,3}[1-9]\d{0,6}$/.test(cellReference)))) {
    throw new Error("보관 원본의 가격이 적힌 페이지 또는 시트와 셀을 입력하세요.");
  }
  const priceType = selected(fields, "priceType", PRICE_TYPES);
  const provider = proposalProvider(priceType);
  const vat = raw(fields, "vat");
  const includedItems = raw(fields, "includedItems").split(",").map((item) => item.trim()).filter(Boolean);
  return {
    name, baseDate, priceType,
    sourceName: archive.name,
    sourceDocument: { archiveId: archive.archiveId },
    sourceLocator: archive.isPdf ? { pageNumber: Number(page) } : { sheetName, cellReference },
    ...(provider ? { dataProvider: provider } : {
      comparableCategory: priceType === "resale" ? "transaction" as const : "presale" as const,
      distanceM: decimal(fields, "distanceM", 0),
      ...(priceType === "resale" ? { dealKind: "trade" as const } : {}),
    }),
    productType: selected(fields, "productType", PRODUCTS),
    areaBasis: selected(fields, "areaBasis", AREAS),
    areaSqm: decimal(fields, "areaSqm", 0.01),
    pricePerPy: decimal(fields, "pricePerPy", 1),
    ...(vat === "" ? {} : { priceIncludesVat: vat === "included" }),
    ...(includedItems.length ? { includedItems } : {}),
  };
}

export function MarketComparableDraftForm({ projectId, sourceReviewHref }: { projectId: string; sourceReviewHref: string }) {
  const [documents, setDocuments] = useState<Archive[] | null>(null);
  const [archiveId, setArchiveId] = useState("");
  const [priceType, setPriceType] = useState("");
  const [preview, setPreview] = useState<{ id: string; draft: Draft } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const form = useRef<HTMLFormElement | null>(null);
  const inFlight = useRef(false);
  const url = apiBase + "/projects/" + encodeURIComponent(projectId);
  const archive = documents?.find((document) => document.archiveId === archiveId);

  async function loadArchives() {
    if (loading || documents !== null) return;
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(url + "/source-documents", { cache: "no-store", headers: authHeaders() });
      if (!response.ok) throw new Error();
      setDocuments(archiveDocuments(await response.json()));
    } catch {
      setError("보관 문서를 불러오지 못했습니다. 다시 확인해 주세요.");
    } finally {
      setLoading(false);
    }
  }

  function showPreview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setNotice(null);
    setError(null);
    if (!archive) return;
    try {
      const draft = readDraft(new FormData(event.currentTarget), archive);
      const prefix = draft.dataProvider ? "market-proposal:" : "market-draft:";
      setPreview({ id: prefix + crypto.randomUUID(), draft });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "비교사례 입력을 확인하세요.");
    }
  }

  async function saveDraft() {
    if (!preview || inFlight.current) return;
    inFlight.current = true;
    setSaving(true);
    setError(null);
    try {
      const bucket = preview.draft.dataProvider ? "priceBenchmarkProposals" : "comparableDrafts";
      const proposal = Boolean(preview.draft.dataProvider);
      const response = await fetch(url, {
        method: "PUT",
        headers: { "Content-Type": "application/json", ...authHeaders() },
        body: JSON.stringify({ market: { [bucket]: { [preview.id]: preview.draft } } }),
      });
      if (!response.ok) {
        if (response.status === 401 || response.status === 403) throw new Error("프로젝트 편집 권한을 확인하세요.");
        throw new Error("비교사례 후보를 저장하지 못했습니다. 같은 내용을 다시 저장할 수 있습니다.");
      }
      setPreview(null);
      setArchiveId("");
      setPriceType("");
      form.current?.reset();
      setNotice(proposal ? "제안가를 시장성 검토 입력으로 저장했습니다. 시장성 화면에서 비교 기준을 확인하세요."
        : "비교사례 후보를 저장했습니다. 다음 PF 검토 실행의 시장 근거에서 원문을 확인하고 채택하세요.");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "비교사례 후보를 저장하지 못했습니다.");
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }

  return (
    <details id="market-comparable-entry" className="rounded-xl border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900"
      onToggle={(event) => { if (event.currentTarget.open) void loadArchives(); }}>
      <summary className="cursor-pointer p-4 font-semibold text-slate-950 dark:text-white">비교사례 근거 추가</summary>
      <div className="space-y-3 border-t border-slate-200 p-4 dark:border-slate-800">
        {error ? <p role="alert" className="text-sm text-rose-700 dark:text-rose-300">{error}</p> : null}
        {notice ? <p role="status" className="text-sm text-emerald-700 dark:text-emerald-300">{notice}</p> : null}
        {loading ? <p role="status" className="text-sm text-slate-600 dark:text-slate-300">보관 원본 확인 중…</p> : null}
        {!loading && documents === null ? (
          <button type="button" className="text-sm font-semibold underline" onClick={() => void loadArchives()}>보관 원본 다시 확인</button>
        ) : null}
        {documents?.length === 0 ? (
          <p className="text-sm text-slate-700 dark:text-slate-200">
            원본을 먼저 보관하세요. <Link href={sourceReviewHref} className="font-semibold underline">문서 검토 열기</Link>
          </p>
        ) : null}
        {documents?.length ? (
          <form ref={form} onSubmit={showPreview} className="space-y-4">
            <fieldset disabled={Boolean(preview)} className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
              <label className="sm:col-span-2">보관 원본
                <select required className={fieldClass} value={archiveId} onChange={(event) => setArchiveId(event.target.value)}>
                  <option value="">문서 선택</option>
                  {documents.map((document) => <option key={document.archiveId} value={document.archiveId}>{document.name}</option>)}
                </select>
              </label>
              <label>비교사례 이름 <input required name="name" maxLength={140} className={fieldClass} /></label>
              {archive?.isPdf ? (
                <label>PDF 페이지 <input required type="number" name="pageNumber" min={1} className={fieldClass} /></label>
              ) : archive ? (
                <>
                  <label>Excel 시트 <input required name="sheetName" maxLength={31} className={fieldClass} /></label>
                  <label>가격 셀 <input required name="cellReference" maxLength={10} className={fieldClass} /></label>
                </>
              ) : null}
              <label>가격 유형
                <select required name="priceType" className={fieldClass} value={priceType} onChange={(event) => setPriceType(event.target.value)}>
                  <option value="">유형 선택</option>
                  {Object.entries(PRICE_TYPES).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              </label>
              <label>상품 유형
                <select required name="productType" className={fieldClass} defaultValue="">
                  <option value="">상품 선택</option>
                  {Object.entries(PRODUCTS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              </label>
              <label>평당가의 면적 기준
                <select required name="areaBasis" className={fieldClass} defaultValue="">
                  <option value="">면적 기준 선택</option>
                  {Object.entries(AREAS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              </label>
              <label>기준 면적(㎡) <input required type="number" name="areaSqm" min="0.01" step="any" className={fieldClass} /></label>
              <label>평당가(원) <input required type="number" name="pricePerPy" min={1} step={1} className={fieldClass} /></label>
              <label>가격 기준일 <input required type="date" name="baseDate" className={fieldClass} /></label>
              {!proposalProvider(priceType) ? (
                <label>사업지에서 직선거리(m) <input required type="number" name="distanceM" min={0} step="any" className={fieldClass} /></label>
              ) : null}
              <label>부가세(선택)
                <select name="vat" className={fieldClass}>
                  <option value="">미확인</option><option value="included">포함</option><option value="excluded">별도</option>
                </select>
              </label>
              <label>포함 품목(선택) <input name="includedItems" maxLength={180} className={fieldClass} placeholder="발코니 확장, 기본 옵션" /></label>
            </fieldset>
            {preview ? (
              <div className="space-y-3 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-slate-800 dark:border-slate-700 dark:bg-slate-800 dark:text-white">
                <p className="font-semibold">{preview.draft.name} · {PRICE_TYPES[preview.draft.priceType]}</p>
                <p>{preview.draft.sourceName} · {"pageNumber" in preview.draft.sourceLocator ? preview.draft.sourceLocator.pageNumber + "쪽"
                  : preview.draft.sourceLocator.sheetName + " " + preview.draft.sourceLocator.cellReference}</p>
                <p>{preview.draft.pricePerPy.toLocaleString("ko-KR")}원/평 · {AREAS[preview.draft.areaBasis]} {preview.draft.areaSqm.toLocaleString("ko-KR", { maximumFractionDigits: 0 })}㎡ · {preview.draft.baseDate}</p>
                <div className="flex flex-wrap gap-2">
                  <button type="button" className="rounded-lg bg-blue-700 px-4 py-2 font-semibold text-white disabled:opacity-50" disabled={saving}
                    onClick={() => void saveDraft()}>{saving ? "저장 중…" : "비교 후보 저장"}</button>
                  <button type="button" className="rounded-lg border border-slate-400 px-4 py-2 font-semibold" disabled={saving}
                    onClick={() => setPreview(null)}>입력 수정</button>
                </div>
              </div>
            ) : <button type="submit" className="rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white">후보 확인</button>}
          </form>
        ) : null}
      </div>
    </details>
  );
}

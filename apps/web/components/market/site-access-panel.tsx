"use client";

import { BusFront, Landmark, LocateFixed, ShoppingBasket, TrainFront, Trees } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { apiBase, authHeaders } from "../../lib/auth-client";
import { projectWorkspaceHref } from "../../lib/project-navigation";
import Link from "next/link";

const categoryDisplay = {
  rail_station: { label: "철도·지하철역", icon: TrainFront },
  bus_stop: { label: "버스 정류소", icon: BusFront },
  park: { label: "공원", icon: Trees },
  daily_amenity: { label: "편의점·대형마트", icon: ShoppingBasket },
  community_facility: { label: "학교·문화·공공시설", icon: Landmark },
};

type CategoryName = keyof typeof categoryDisplay;

interface SiteAccessCategory {
  id: CategoryName;
  status: "available" | "partial" | "not_configured" | "provider_unavailable";
  radiusM: number;
  count: number | null;
  source: { name: string; url: string };
  examples: Array<{ id: string; name: string; distanceM: number; sourceUrl: string }>;
}

interface SiteAccessResult {
  schemaVersion: "realytics-site-access-v1";
  projectId: string;
  status: "available" | "partial" | "not_configured" | "provider_unavailable" | "location_required" | "busy";
  radiusM: number;
  center: { lat: number; lng: number } | null;
  focusPnu: string | null;
  categories: SiteAccessCategory[];
}

interface SiteAccessProps {
  projectId: string;
  focusPnu?: string;
  track?: string;
}

const integer = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });

export function SiteAccessPanel(props: SiteAccessProps) {
  return <SiteAccessLookup key={JSON.stringify([props.projectId, props.focusPnu])} {...props} />;
}

function SiteAccessLookup({ projectId, focusPnu, track }: SiteAccessProps) {
  const [radius, setRadius] = useState(500);
  const [result, setResult] = useState<SiteAccessResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const currentRequest = useRef<AbortController | null>(null);

  useEffect(() => () => currentRequest.current?.abort(), []);

  async function lookup() {
    if (currentRequest.current) return;
    const controller = new AbortController();
    currentRequest.current = controller;
    setLoading(true);
    setResult(null);
    setError(null);
    const search = new URLSearchParams({ radius_m: String(radius) });
    if (focusPnu) search.set("focus_pnu", focusPnu);
    try {
      const res = await fetch(`${apiBase}/projects/${encodeURIComponent(projectId)}/site-access?${search}`, {
        cache: "no-store",
        headers: authHeaders("web"),
        signal: controller.signal,
      });
      if (!res.ok) throw new Error("site-access failed");
      const data = await res.json() as SiteAccessResult;
      if (data.schemaVersion !== "realytics-site-access-v1"
          || data.projectId !== projectId || data.focusPnu !== (focusPnu ?? null)
          || data.radiusM !== radius || !Array.isArray(data.categories)) {
        throw new Error("unexpected site-access response");
      }
      if (!controller.signal.aborted) setResult(data);
    } catch {
      if (!controller.signal.aborted) setError("주변 시설을 조회하지 못했습니다. 잠시 후 다시 시도해 주세요.");
    } finally {
      if (currentRequest.current === controller) currentRequest.current = null;
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  return (
    <section aria-label="사업지 주변 시설" className="space-y-4 rounded-xl border border-re-border bg-re-surface p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="flex items-center gap-2 font-black text-re-text">
            <LocateFixed className="h-5 w-5 text-sky-600" aria-hidden="true" /> 사업지 주변 시설
          </h2>
          <p className="mt-1 text-sm text-re-muted">선택한 필지 경계에서 확인한 직선거리 기준입니다.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select aria-label="주변 시설 검색 반경" disabled={loading} value={radius} onChange={(event) => {
            setRadius(Number(event.target.value));
            setResult(null);
            setError(null);
          }} className="rounded-lg border border-re-border bg-re-surface px-3 py-2 text-sm text-re-text">
            <option value={500}>반경 500m</option>
            <option value={1000}>반경 1km</option>
          </select>
          <button type="button" disabled={loading} onClick={() => void lookup()} className="rounded-lg bg-sky-700 px-4 py-2 text-sm font-bold text-white hover:bg-sky-800 disabled:opacity-50">
            {loading ? "조회 중…" : "주변 시설 조회"}
          </button>
        </div>
      </div>
      {error ? <p role="alert" className="text-sm text-rose-700 dark:text-rose-300">{error}</p> : null}
      {result?.status === "location_required" ? (
        <p role="status" className="rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
          검색 중심점을 확인할 수 없습니다. 필지 PNU와 경계를 먼저 확인해 주세요.{" "}
          <Link className="font-bold underline underline-offset-2" href={projectWorkspaceHref(projectId, "land", track)}>토지 검토로 이동</Link>
        </p>
      ) : null}
      {result?.status === "not_configured" ? <p role="status" className="text-sm text-re-muted">주변 시설 데이터 제공자 연결이 필요합니다.</p> : null}
      {result?.status === "provider_unavailable" ? <p role="status" className="text-sm text-re-muted">주변 시설 데이터 제공자가 응답하지 않습니다. 잠시 후 다시 조회해 주세요.</p> : null}
      {result?.status === "busy" ? <p role="status" className="text-sm text-re-muted">조회 요청이 많습니다. 잠시 후 다시 조회해 주세요.</p> : null}
      {result && result.categories.length > 0 ? (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
            {result.categories.map((category) => <CategoryCard key={category.id} category={category} />)}
          </div>
          <p className="text-xs text-re-muted">사업지 경계 범위의 중앙점 기준입니다. 정류소는 방향별 등록 지점을 세며, 1km 검색에서도 공공데이터 제공 범위인 500m까지 조회합니다. 단지 내부 부대시설은 여기에 포함되지 않습니다.</p>
        </>
      ) : null}
    </section>
  );
}

function CategoryCard({ category }: { category: SiteAccessCategory }) {
  const display = categoryDisplay[category.id];
  if (!display) return null;
  const Icon = display.icon;
  const statusLabel = category.status === "partial" ? "일부 확인"
    : category.status === "not_configured" ? "연결 필요"
      : category.status === "provider_unavailable" ? "조회 불가" : "조회 완료";
  return (
    <article className="min-w-0 space-y-2 rounded-lg border border-re-border p-3">
      <h3 className="flex items-center gap-2 text-sm font-bold text-re-text">
        <Icon className="h-4 w-4 shrink-0 text-sky-600" aria-hidden="true" /> {display.label}
      </h3>
      <p className="text-base font-bold text-re-text">
        {category.count === null ? "미확인" : category.status === "partial" && category.count === 0
          ? "확인된 시설 없음" : `${integer.format(category.count)}곳`}
      </p>
      <p className="text-xs text-re-muted">{statusLabel} · 반경 {integer.format(category.radiusM)}m</p>
      {category.examples.length ? (
        <details className="text-sm text-re-text">
          <summary className="cursor-pointer text-xs font-bold">가까운 시설 보기</summary>
          <ul className="mt-2 space-y-2">
            {category.examples.map((item) => (
              <li key={item.id} className="flex flex-wrap justify-between gap-x-2">
                <a href={item.sourceUrl} target="_blank" rel="noreferrer" className="break-keep underline underline-offset-2">{item.name}</a>
                <span className="text-xs text-re-muted">{integer.format(item.distanceM)}m</span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      <a href={category.source.url} target="_blank" rel="noreferrer" className="block text-xs text-re-muted underline underline-offset-2">{category.source.name}</a>
    </article>
  );
}

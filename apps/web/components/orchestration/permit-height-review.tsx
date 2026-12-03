import { displayText } from "../../lib/workspace-context";

type LegalRatioRow = {
  canonicalField?: string;
  field?: string;
  value?: number | string | null;
  unit?: string;
  legalBasis?: string;
  authorityStatus?: "verified" | "candidate" | "missing";
};

export interface PermitHeightDevelopment {
  representativeOnly?: boolean;
  envelope?: {
    schemaVersion?: string;
    aggregationApprovalStatus?: string;
    reportGrade?: boolean;
    eligibility?: string;
    blockingCodes?: string[];
    effectiveLegalFar?: number | null;
    effectiveLegalBcr?: number | null;
    farCountedGfaCapacitySqm?: number | null;
    buildingFootprintCapacitySqm?: number | null;
  } | null;
}

export interface PermitHeightAnalysis {
  status?: string;
  areaLawTable?: LegalRatioRow[];
  missingRequiredInputs?: string[];
  conditionalFindings?: string[];
  breaches?: string[];
  lawSources?: Array<{ name?: string; url?: string; article?: string; sourceType?: string }>;
  permitRouteReview?: {
    useClassification?: string;
    routes?: Array<{ code?: string; label?: string; lawBasis?: string }>;
    requiredChecks?: string[];
    plannedDate?: string | number | null;
    approvalEvidenceStatus?: string;
    approvalDocumentLocators?: Array<{ route?: string; sourceDocumentId?: string; pageNumber?: number; sheetName?: string; cell?: string }>;
  };
  heightReview?: {
    jurisdictionCandidate?: string | null;
    plannedHeightM?: number | null;
    candidateLimitM?: number | null;
    confirmedLimitM?: number | null;
    findings?: string[];
    parcelReviews?: Array<{
      parcelIndex?: number;
      parcelLabel?: string;
      pnu?: string;
      zoning?: string;
      districtUnitPlan?: string;
      designations?: string[];
      sourceLocator?: { sourceType?: string; sourceUrl?: string; apiRowId?: string; sourceName?: string };
    }>;
  };
}

function measured(value: unknown, unit: string) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return "미확인";
  const prefix = Number.isInteger(value) ? "" : "약 ";
  return `${prefix}${value.toLocaleString("ko-KR", { maximumFractionDigits: 0 })}${unit}`;
}

const useLabels: Record<string, string> = {
  housing: "주택",
  officetel: "오피스텔",
  mixed_use: "복합용도",
  non_housing: "비주택",
};

const developmentStatusLabels: Record<string, string> = {
  not_assessable: "자료 확인 필요",
  blocked: "계획과 기준 대조 필요",
  conditional: "조건 검토 필요",
  conditionally_feasible: "입력 기준 예비 검토",
};

function DevelopmentLimits({ analysis, development }: { analysis: PermitHeightAnalysis; development: PermitHeightDevelopment }) {
  const rows = analysis.areaLawTable ?? [];
  const ratio = (key: string) => rows.find((row) => row.canonicalField === "regulation." + key);
  const envelope = development.envelope;
  const capacity = !development.representativeOnly && envelope?.schemaVersion === "realytics-buildable-envelope-v1"
    && Array.isArray(envelope.blockingCodes) && envelope.blockingCodes.length === 0
    && (envelope.eligibility === "conditional" || envelope.eligibility === "eligible") ? envelope : null;
  const approvedCapacity = capacity?.reportGrade === true && capacity.aggregationApprovalStatus === "approved";
  const metrics = [
    { label: "용적률", legal: ratio("legal_far"), planned: ratio("applied_far")?.value, approved: approvedCapacity && capacity?.effectiveLegalFar },
    { label: "건폐율", legal: ratio("legal_bcr"), planned: ratio("applied_bcr")?.value, approved: approvedCapacity && capacity?.effectiveLegalBcr },
  ];
  const capacityMetrics = [
    { label: "용적률 산정 연면적", value: capacity?.farCountedGfaCapacitySqm },
    { label: "건축면적", value: capacity?.buildingFootprintCapacitySqm },
  ].filter(({ value }) => typeof value === "number" && Number.isFinite(value) && value >= 0);
  const conditionalFindings = (analysis.conditionalFindings ?? []).filter((item) => !analysis.heightReview?.findings?.includes(item));
  const breaches = analysis.breaches?.length
    ? approvedCapacity ? analysis.breaches : ["입력된 계획과 법정 기준 후보의 차이를 확인해 주세요."]
    : [];
  const findings = [...new Set([...breaches, ...conditionalFindings])];

  return <section aria-label="개발 가능성·면적 기준" className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="font-black text-slate-950 dark:text-white">개발 가능성·면적 기준</h3>
      {analysis.status && developmentStatusLabels[analysis.status] ? <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold dark:bg-slate-800">
        {developmentStatusLabels[analysis.status]}
      </span> : null}
    </div>
    {development.representativeOnly ? <p className="mt-2 text-xs leading-5 text-slate-600 dark:text-slate-300">대표 필지 기준 예비 검토입니다. 사업지 전체를 검토하려면 편입 필지 목록이 필요합니다.</p> : null}
    <table className="mt-3 w-full table-fixed text-left text-sm">
      <caption className="sr-only">계획 용적률·건폐율 및 법정 기준 비교</caption>
      <thead className="border-b border-slate-200 text-xs text-slate-600 dark:border-slate-700 dark:text-slate-300">
        <tr><th scope="col" className="w-1/5 pb-2">항목</th><th scope="col" className="w-2/5 px-1 pb-2">계획</th><th scope="col" className="px-1 pb-2">법정 기준</th></tr>
      </thead>
      <tbody>{metrics.map(({ label, legal, planned, approved }) => {
        const legalDisplay = measured(legal?.authorityStatus === "missing" ? null : legal?.value, "%");
        const confirmed = legal?.authorityStatus === "verified"
          || (!legal?.authorityStatus && typeof legal?.value === "number" && legal.value === approved);
        return <tr key={label} className="border-b border-slate-100 align-top last:border-0 dark:border-slate-800">
          <th scope="row" className="py-2 font-semibold">{label}</th>
          <td className="break-words px-1 py-2 tabular-nums">{measured(planned, "%")}</td>
          <td className="break-words px-1 py-2 tabular-nums">{legalDisplay}
            {legalDisplay !== "미확인" ? <span className="block text-xs text-slate-600 dark:text-slate-300">{confirmed ? "승인된 산정 기준" : "후보 · 적용 근거 확인 필요"}</span> : null}
          </td>
        </tr>;
      })}</tbody>
    </table>
    {capacityMetrics.length ? <div className="mt-3 rounded-lg bg-slate-50 p-3 dark:bg-slate-800">
      <h4 className="text-sm font-bold">{approvedCapacity ? "승인된 필지 합산 산정" : "필지 합산 산정 후보"}</h4>
      <dl className="mt-2 grid grid-cols-2 gap-3">
        {capacityMetrics.map(({ label, value }) => <div key={label} className="min-w-0">
          <dt className="text-xs text-slate-600 dark:text-slate-300">{label}</dt>
          <dd className="break-words font-semibold tabular-nums">{measured(value, "㎡")}</dd>
        </div>)}
      </dl>
    </div> : null}
    {analysis.missingRequiredInputs?.length ? <p className="mt-2 text-xs leading-5 text-slate-600 dark:text-slate-300">
      확인할 입력 · {analysis.missingRequiredInputs.join(" · ")}
    </p> : null}
    {findings.length ? <ul className="mt-2 list-disc space-y-1 pl-5 text-xs leading-5">{findings.map((item) => <li key={item}>{item}</li>)}</ul> : null}
  </section>;
}

export function PermitHeightReview({ analysis, development, collapseDetails }: {
  analysis?: PermitHeightAnalysis;
  development?: PermitHeightDevelopment;
  collapseDetails?: boolean;
}) {
  const permit = analysis?.permitRouteReview;
  const height = analysis?.heightReview;
  const citations = analysis?.lawSources?.filter((source) => source.sourceType && source.url && /^https?:\/\//i.test(source.url));
  const showDevelopment = development && analysis && (analysis.status || analysis.areaLawTable?.length || development.envelope);
  if (!permit && !height && !showDevelopment) return null;

  const details = permit || height ? <>
      <div className="grid gap-3 md:grid-cols-2">
        {permit ? (
          <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
            <h3 className="font-black text-slate-950 dark:text-white">인허가 경로</h3>
            <p className="mt-1">계획 용도 · {useLabels[permit.useClassification ?? ""] ?? "미확인"}</p>
            {permit.routes?.length ? (
              <ul className="mt-2 space-y-1">
                {permit.routes.map((route, index) => (
                  <li key={route.code ?? index} className="font-semibold">
                    {route.label}{route.lawBasis ? <span className="ml-2 font-normal text-slate-500">{route.lawBasis}</span> : null}
                  </li>
                ))}
              </ul>
            ) : null}
            <p className="mt-2">계획 일정 · {typeof permit.plannedDate === "number" ? `사업 ${permit.plannedDate}개월차` : displayText(permit.plannedDate, "미확인")}</p>
            <p className="mt-1 font-semibold text-amber-700 dark:text-amber-300">
              {permit.approvalEvidenceStatus === "source_review_required" ? "승인 문서의 효력과 대상 필지 검토 필요" : "발급된 승인·허가 문서 미확인"}
            </p>
            {permit.approvalDocumentLocators?.map((item, index) => (
              <p key={index} className="mt-1 text-xs text-slate-500">
                {permit.routes?.find((route) => route.code === item.route)?.label ?? "인허가 문서"} 근거 · {item.pageNumber ? `${item.pageNumber}쪽` : [item.sheetName, item.cell].filter(Boolean).join(" · ")}
              </p>
            ))}
            {permit.requiredChecks?.length ? <ul className="mt-2 list-disc space-y-1 pl-5 text-xs">{permit.requiredChecks.map((check) => <li key={check}>{check}</li>)}</ul> : null}
          </div>
        ) : null}
        {height ? (
          <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
            <h3 className="font-black text-slate-950 dark:text-white">최고 허용 높이</h3>
            <dl className="mt-1 space-y-1">
              <div className="flex justify-between gap-3"><dt>조례 검색 관할 후보</dt><dd>{displayText(height.jurisdictionCandidate, "미확인")}</dd></div>
              <div className="flex justify-between gap-3"><dt>확인된 허용 높이</dt><dd className="font-semibold">{measured(height.confirmedLimitM, "m")}</dd></div>
              <div className="flex justify-between gap-3"><dt>계획 높이</dt><dd>{measured(height.plannedHeightM, "m")}</dd></div>
              {height.candidateLimitM != null ? <div className="flex justify-between gap-3"><dt>검증 대기 높이 기준</dt><dd>{measured(height.candidateLimitM, "m")}</dd></div> : null}
            </dl>
            {height.findings?.length ? <ul className="mt-2 list-disc space-y-1 pl-5 text-xs">{height.findings.map((finding) => <li key={finding}>{finding}</li>)}</ul> : null}
          </div>
        ) : null}
      </div>
      {height?.parcelReviews?.length ? (
        <details className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
          <summary className="cursor-pointer font-bold">필지별 지구단위계획 근거 {height.parcelReviews.length}건</summary>
          <div className="mt-2 overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="text-slate-500"><tr><th className="p-2">필지</th><th className="p-2">PNU</th><th className="p-2">용도지역</th><th className="p-2">지구단위계획</th><th className="p-2">토지이용 지정</th><th className="p-2">출처</th></tr></thead>
              <tbody>
                {height.parcelReviews.map((parcel, index) => {
                  const url = parcel.sourceLocator?.sourceUrl;
                  const source = parcel.sourceLocator?.sourceName ?? "토지이용계획 근거";
                  return (
                    <tr key={parcel.parcelIndex ?? index} className="border-t border-slate-200 dark:border-slate-700">
                      <th scope="row" className="p-2">{displayText(parcel.parcelLabel, `필지 ${parcel.parcelIndex ?? index + 1}`)}</th>
                      <td className="p-2">{displayText(parcel.pnu, "미확인")}</td>
                      <td className="p-2">{displayText(parcel.zoning, "미확인")}</td>
                      <td className="p-2">{displayText(parcel.districtUnitPlan, "미확인")}</td>
                      <td className="p-2">{parcel.designations?.join(" · ") || "미확인"}</td>
                      <td className="p-2">{url && /^https?:\/\//i.test(url) ? <a href={url} target="_blank" rel="noreferrer" className="font-semibold text-indigo-700 underline dark:text-indigo-300">{source}</a> : parcel.sourceLocator?.apiRowId ? source : "미확인"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </details>
      ) : null}
      {citations?.length ? (
        <details className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
          <summary className="cursor-pointer font-bold">조회된 법령·조례 근거</summary>
          <ul className="mt-2 space-y-1 text-xs">
            {citations.map((source, index) => (
              <li key={index}><a href={source.url} target="_blank" rel="noreferrer" className="font-semibold text-indigo-700 underline dark:text-indigo-300">{displayText(source.name, "법령 원문")} {source.article}</a></li>
            ))}
          </ul>
        </details>
      ) : null}
    </> : null;

  return <div className="space-y-3 text-sm text-slate-700 dark:text-slate-200">
    {showDevelopment && development && analysis ? <DevelopmentLimits analysis={analysis} development={development} /> : null}
    {collapseDetails && details ? <details className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
      <summary className="cursor-pointer font-semibold text-slate-950 dark:text-white">인허가 경로·높이 근거</summary>
      <div className="mt-3 space-y-3">{details}</div>
    </details> : details}
  </div>;
}

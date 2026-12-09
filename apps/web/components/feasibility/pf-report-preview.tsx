"use client";

import { useState, type ReactNode } from "react";
import { BarChart3, FileText, Link2 } from "lucide-react";
import { cashflowFromResult } from "../../lib/project-client";
import { phase11SectionOrder } from "../../lib/report-types";
import { isIntegratedFeasibilityStatement, type IntegratedFeasibilityStatement, type StatementSource } from "../../lib/integrated-feasibility-statement";
import { CashFlowPeriodChart } from "./cash-flow-period-chart";
import type { ReportCashFlowSnapshot } from "./comparison-report-review";

type ReportSnapshot = ReportCashFlowSnapshot & { inputSnapshot?: Record<string, unknown> };

export interface ReportPreviewContent {
  title?: string;
  sections?: Record<string, unknown>;
  sectionOrder?: ReadonlyArray<{ key: string; title: string }>;
  cashFlowCalculationSnapshot?: ReportSnapshot;
  integratedFeasibilityStatement?: unknown;
}

interface PreviewProps {
  content?: ReportPreviewContent;
  markdown?: string;
  title?: string;
  status?: string;
  version?: number;
  loading: boolean;
  evidence?: Array<{ sectionKey?: string; linkedRecordCount?: number }>;
  supplementalIntegratedStatement?: unknown;
  statementRunId?: string;
  statementInputHash?: string;
}

const card = "min-w-0 rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-800 dark:bg-slate-900";
const figure = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });
const labelOverrides: Record<string, string> = {
  contract: "계약금", interim: "중도금", balance: "잔금", total: "합계",
  apartment: "공동주택", retail: "상가", officetel: "오피스텔",
  period: "기간", monthIndex: "월차", units: "세대수", typeName: "주택형",
  totalRevenue: "총수입", totalProjectCost: "총지출", maxMinus: "최대 자금 부족",
  endingCash: "기말 현금 잔액", calculationRunId: "저장 계산 기록",
  status: "상태", assumption: "검토 기준", summary: "요약",
  projectName: "사업명", reviewDate: "검토일", financialInstitution: "금융기관", reviewSummary: "검토 요약",
  pnu: "필지고유번호", address: "주소", parcels: "필지", marketAssessment: "시장 평가",
  projectType: "사업 유형", priceReasonableness: "분양가 적정성", competitors: "비교 사업지",
};

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function formatWon(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) ? figure.format(value) + "원" : "미확인";
}

function fieldValue(value: unknown, label = "", unit?: string): string {
  if (typeof value === "number" && Number.isFinite(value)) {
    if (label.endsWith("(소수)")) return figure.format(value * 100) + "%";
    const suffix = /\(원\)$/.test(label) ? "원" : /\(%\)$/.test(label) ? "%" : unit ?? "";
    return figure.format(value) + suffix;
  }
  if (typeof value === "boolean") return value ? "예" : "아니오";
  return typeof value === "string" && value.trim() ? value : "미확인";
}

function ReportTable({ title, columns, rows }: { title: string; columns: string[]; rows: ReactNode[][] }) {
  return (
    <div tabIndex={0} role="region" aria-label={title} className="max-h-80 min-w-0 max-w-full overflow-auto rounded-lg border border-slate-200 focus-visible:outline-blue-600 dark:border-slate-700">
      <table className="w-full border-collapse text-sm tabular-nums">
        <caption className="sr-only">{title}</caption>
        <thead className="sticky top-0 bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-100">
          <tr>{columns.map((column, index) => <th key={index} scope="col" className="whitespace-nowrap px-3 py-2 text-left font-semibold">{column}</th>)}</tr>
        </thead>
        <tbody>{rows.map((row, index) => (
          <tr key={index} className="border-t border-slate-100 align-top even:bg-slate-50/60 dark:border-slate-800 dark:even:bg-slate-800/40">
            {row.map((value, col) => <td key={col} className="min-w-20 break-words px-3 py-2 leading-5">{value}</td>)}
          </tr>
        ))}</tbody>
      </table>
    </div>
  );
}

function SectionValue({ value, label, unit }: { value: unknown; label: string; unit?: string }): ReactNode {
  if (Array.isArray(value)) {
    if (!value.length) return <p className="text-slate-500">저장 항목이 없습니다.</p>;
    const records = value.map(asRecord);
    const columns = Array.from(new Set(records.flatMap((item) => Object.keys(item))));
    if (columns.length && columns.length <= 8 && value.every((row) => typeof row === "object" && row !== null && !Array.isArray(row))
      && records.every((row) => Object.values(row).every((cell) => cell === null || typeof cell !== "object"))) {
      return <ReportTable title={label} columns={columns.map((key) => labelOverrides[key] ?? key)}
        rows={records.map((row) => columns.map((key) => fieldValue(row[key], key, key === "금액" ? unit : undefined)))} />;
    }
    return <ul className="space-y-2 border-l border-slate-200 pl-3 dark:border-slate-700">{value.map((item, index) => (
      <li key={index}><SectionValue value={item} label={label} unit={unit} /></li>
    ))}</ul>;
  }
  if (value && typeof value === "object") {
    return <dl className="space-y-2">{Object.entries(asRecord(value)).map(([key, item]) => {
      const fieldLabel = labelOverrides[key] ?? key;
      return <div key={key} className="min-w-0 border-b border-slate-100 py-2 last:border-b-0 dark:border-slate-800">
        <dt className="mb-1 break-words text-xs font-semibold text-slate-600 dark:text-slate-300">{fieldLabel}</dt>
        <dd className="min-w-0 break-words"><SectionValue value={item} label={fieldLabel} unit={unit} /></dd>
      </div>;
    })}</dl>;
  }
  return <span className="whitespace-pre-line break-words">{fieldValue(value, label, label === "총사업비 예산" || label === "기타 우선비용 입력" ? unit : undefined)}</span>;
}

function ReportDisclosure({ title, className, children }: {
  title: ReactNode;
  className: string;
  children: () => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return <details className={className} onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer text-sm font-bold leading-6 hover:text-blue-700 dark:hover:text-blue-300">{title}</summary>
    {open ? children() : null}
  </details>;
}

function LegacyReport({ markdown }: { markdown: string }) {
  return <div className={card + " space-y-2 p-5 text-sm leading-6"}>
    {markdown.split(/\r?\n/).filter((line) => line.trim()).map((line, index) => {
      const heading = line.match(/^#{1,6}\s+(.+)$/);
      if (heading) return <h3 key={index} className="pt-2 text-base font-bold text-slate-950 dark:text-slate-50">{heading[1]}</h3>;
      const item = line.replace(/^\s*[-*]\s+/, "");
      return <p key={index} className="break-words">{item}</p>;
    })}
  </div>;
}

function statementSource(source?: StatementSource | null): string {
  return [source?.sheetName, source?.cell].filter(Boolean).join("!") || "—";
}

function IntegratedFeasibilityPreview({ statement, supplemental }: {
  statement: IntegratedFeasibilityStatement;
  supplemental: boolean;
}) {
  const cashFlow = statement.cashFlow;
  const span = [cashFlow.baseMonth, cashFlow.lastMonth].filter(Boolean).join(" ~ ");
  const cashMetrics = [
    ["현금 수입 합계", cashFlow.totalReceiptsWon], ["현금 지급 합계", cashFlow.totalPaymentsWon],
    ["PF 인출 합계", cashFlow.totalDrawWon], ["대출 원금 상환 합계", cashFlow.totalRepaymentWon],
    ["기말 현금 잔액", cashFlow.endingCashWon], ["조달 전 최대 자금부족", cashFlow.peakFundingNeedWon],
  ] as const;

  return <section aria-labelledby="pf-integrated-feasibility" className={card + " space-y-4 p-4 sm:p-5"}>
    <div className="space-y-1">
      <h3 id="pf-integrated-feasibility" className="font-bold">통합 사업수지</h3>
      <p className="text-sm text-slate-600 dark:text-slate-300">
        {statement.basis === "archived_plan" ? "보관 원본의 사업계획 금액" : "저장 계산의 사업 예산"}
        {statement.source?.name ? " · " + statement.source.name : ""}
      </p>
      <p className="break-all text-xs text-slate-500 dark:text-slate-400">계산 기록 {statement.calculationRunId}</p>
      {supplemental ? <p className="text-xs text-slate-500 dark:text-slate-400">보고서와 연결된 저장 계산의 참고표입니다.</p> : null}
    </div>
    <div className="space-y-3">
      {statement.sections.map((section) => {
        const detailedGroups = section.groups.filter((group) =>
          group.lines.length > 0 && (group.includeInSectionTotal !== false || group.total.amountWon !== null));
        return <div key={section.key} className="space-y-2">
          <h4 className="font-semibold">{section.title}</h4>
          <ReportTable title={section.title + " 소계"} columns={["항목", "금액", "원본 위치"]}
            rows={[
              ...section.groups.flatMap((group) => {
                const referenceOnly = group.includeInSectionTotal === false;
                const entries = referenceOnly && group.total.amountWon === null && group.lines.length
                  ? group.lines : [{ ...group.total, label: group.label }];
                return entries.map(({ label, amountWon, source }) => [
                  referenceOnly ? label + " · 원본 참고, 총계 제외" : label, formatWon(amountWon), statementSource(source),
                ]);
              }),
              ["합계", formatWon(section.total.amountWon), statementSource(section.total.source)],
            ]} />
          {detailedGroups.length > 0 ? <ReportDisclosure
            className="rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700" title={section.title + " 세부 항목"}>
            {() => <div className="mt-3 space-y-3">{detailedGroups.map((group) => <div key={group.key} className="space-y-1">
              <p className="text-sm font-semibold">{group.label}</p>
              {group.total.differenceWon ? <p className="text-xs text-slate-600 dark:text-slate-300">
                원본 소계와 세부 항목 합계의 차이 {formatWon(group.total.differenceWon)}
              </p> : null}
              <ReportTable title={group.label} columns={["항목", "금액", "매출 대비", "원본 위치"]}
                rows={group.lines.map((line) => [line.label, formatWon(line.amountWon),
                  line.ratio == null ? "—" : figure.format(line.ratio * 100) + "%", statementSource(line.source)])} />
            </div>)}</div>}
          </ReportDisclosure> : null}
        </div>;
      })}
    </div>
    <div className="space-y-2">
      <h4 className="font-semibold">저장 계산 현금흐름</h4>
      <p className="text-sm text-slate-600 dark:text-slate-300">{span ? span + " · " : ""}{figure.format(cashFlow.periodCount)}개 기간</p>
      <ReportTable title="통합 사업수지의 저장 현금흐름" columns={["항목", "금액"]}
        rows={cashMetrics.map(([label, value]) => [label, formatWon(value)])} />
    </div>
  </section>;
}

export function PfReportPreview({ content, markdown, title, status, version, loading, evidence = [],
  supplementalIntegratedStatement, statementRunId, statementInputHash }: PreviewProps) {
  const snapshot = content?.cashFlowCalculationSnapshot;
  const sections = content?.sections ?? {};
  const sectionOrder = new Map((content?.sectionOrder ?? []).map((section) => [section.key, section.title]));
  for (const section of phase11SectionOrder) if (!sectionOrder.has(section.key)) sectionOrder.set(section.key, section.title);
  const cashflow = snapshot?.calculationRunId ? cashflowFromResult(snapshot.resultSnapshot, "pf_review_orchestration", {
    runId: snapshot.calculationRunId,
    completedAt: snapshot.createdAt,
    inputSnapshot: snapshot.inputSnapshot,
  }) : null;
  const summary = asRecord(snapshot?.resultSnapshot?.summary);
  const captured = snapshot ? asRecord(snapshot.resultSnapshot).sourceBasis === "captured_workbook_cash_flow" : false;
  const metrics = [
    [captured ? "영업 현금 수입" : "총수입", summary.totalRevenue],
    [captured ? "영업 현금 지급" : "총사업비", summary.totalProjectCost],
    ["최대 자금 부족", typeof summary.maxMinus === "number" && summary.maxMinus <= 0 ? Math.abs(summary.maxMinus) : undefined],
    ["기말 현금 잔액", summary.endingCash],
  ] as const;
  const funding = statementRunId && asRecord(sections.pfFundingComparison)["기준 현금흐름 계산"] === statementRunId
    ? sections.pfFundingComparison : undefined;
  const sensitivity = statementRunId && asRecord(sections.discountStressSensitivity)["기준 현금흐름 계산"] === statementRunId
    ? sections.discountStressSensitivity : undefined;
  const hasSections = Array.from(sectionOrder.keys()).some((key) => key in sections);
  const published = status === "published";
  const embeddedStatement = content?.integratedFeasibilityStatement;
  const supplemental = embeddedStatement == null && supplementalIntegratedStatement != null && !published;
  const selectedStatement = embeddedStatement ?? (supplemental ? supplementalIntegratedStatement : undefined);
  const statement = isIntegratedFeasibilityStatement(selectedStatement) && selectedStatement.calculationRunId === statementRunId
    && (!statementInputHash || selectedStatement.financialInputHash === statementInputHash) ? selectedStatement : undefined;

  return (
    <section aria-labelledby="pf-report-preview" aria-busy={loading} className="min-w-0 space-y-4">
      <header className="rounded-xl border border-blue-200 bg-gradient-to-br from-blue-50 to-white p-5 shadow-sm sm:p-6 dark:border-blue-900 dark:from-slate-800 dark:to-slate-900">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 id="pf-report-preview" className="flex items-center gap-2 font-bold text-blue-800 dark:text-blue-200">
              <FileText className="h-4 w-4" aria-hidden="true" />
              보고서 미리보기
            </h2>
            {!loading && (content || markdown) ? <p className="mt-2 break-words text-xl font-extrabold tracking-tight text-slate-950 sm:text-2xl dark:text-white">{title || content?.title || "PF 심사보고서"}</p> : null}
          </div>
          {!loading && (content || markdown) ? <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
            {version != null ? <span className="rounded-full border border-slate-200 bg-white px-2.5 py-1 text-slate-700 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200">버전 {version}</span> : null}
            <span className={published ? "rounded-full bg-emerald-100 px-2.5 py-1 text-emerald-900" : "rounded-full bg-amber-100 px-2.5 py-1 text-amber-900"}>{published ? "최종 발행" : "검토 초안"}</span>
          </div> : null}
        </div>
        {loading ? <p role="status" className="mt-3 text-sm text-slate-600 dark:text-slate-300">저장한 보고서를 불러오는 중입니다.</p>
          : !(content || markdown) ? <p className="mt-3 text-sm text-slate-600 dark:text-slate-300">저장된 보고서가 없습니다. 위에서 계산을 선택해 초안을 만들어 주세요.</p>
            : <p className="mt-3 text-sm leading-6 text-slate-600 dark:text-slate-300">{published ? "발행된 보고서에 저장된 내용을 표시합니다." : "검토에 사용한 자료와 계산을 확인하세요."}</p>}
        {!loading && snapshot?.calculationRunId ? <p className="mt-2 break-all text-xs text-slate-600 dark:text-slate-300">현금흐름 계산 기록 <span className="font-semibold">{snapshot.calculationRunId}</span></p> : null}
        {!loading && evidence.some((link) => (link.linkedRecordCount ?? 0) > 0) ? <a href="#report-saved-evidence" className="mt-3 inline-flex items-center gap-2 text-sm font-bold text-blue-800 underline-offset-4 hover:underline dark:text-blue-200">
          <Link2 className="h-4 w-4" aria-hidden="true" /> 문단별 근거 확인
        </a> : null}
      </header>

      {!loading && snapshot?.calculationRunId ? <dl aria-label="저장된 현금흐름 주요 지표" className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        {metrics.map(([label, value]) => <div key={label} className={card + " px-3 py-3 sm:px-4"}>
          <dt className="text-xs font-semibold text-slate-600 dark:text-slate-300">{label}</dt>
          <dd className="mt-1 break-words text-base font-bold tabular-nums text-slate-950 sm:text-lg dark:text-white">{formatWon(value)}</dd>
        </div>)}
      </dl> : null}

      {!loading && snapshot?.calculationRunId ? (
        cashflow ? <CashFlowPeriodChart cashflow={cashflow} /> : <p className={card + " flex items-center gap-2 p-4 text-sm text-slate-600 dark:text-slate-300"}><BarChart3 className="h-4 w-4 shrink-0" aria-hidden="true" /> 저장된 기간별 현금흐름이 없습니다.</p>
      ) : null}

      {!loading && funding ? <ReportDisclosure className={card + " px-4 py-3"} title="PF 일시·분할 인출과 필수사업비">
        {() => <div className="space-y-3 py-3 text-sm leading-6"><SectionValue value={funding} label="PF 인출 비교" /></div>}
      </ReportDisclosure> : null}

      {!loading && sensitivity ? <ReportDisclosure className={card + " px-4 py-3"} title="할인 민감도와 최소 EXIT 분양률">
        {() => <div className="space-y-3 py-3 text-sm leading-6">
          <SectionValue value={sensitivity} label="할인 민감도와 최소 EXIT 분양률" />
        </div>}
      </ReportDisclosure> : null}

      {!loading && statement ? <IntegratedFeasibilityPreview statement={statement} supplemental={supplemental} /> : null}
      {!loading && selectedStatement != null && !statement ? <p role="status" className="text-sm text-amber-800 dark:text-amber-200">
        보고서와 통합 사업수지에 연결된 계산 기록을 확인할 수 없습니다.
      </p> : null}

      {!loading && snapshot?.calculationRunId && cashflow ? <ReportDisclosure className={card + " px-4 py-3"}
        title={<>현금흐름 표 <span className="ml-1 font-normal text-slate-500">({cashflow.monthly.length}개 기간)</span></>}>
        {() => <div className="mt-3">
          <ReportTable title="기간별 현금흐름" columns={["기간", captured ? "영업 수입" : "수입", captured ? "영업 지급" : "지출", captured ? "조달 전 누적 영업현금" : "누적 잔액"]}
            rows={cashflow.monthly.map((row) => [row.period, ...[row.cashInEok, row.cashOutEok, row.cumulativeEok].map((amount) => formatWon(amount === null ? null : amount * 100_000_000))])} />
        </div>}
      </ReportDisclosure> : null}

      {!loading && hasSections ? <div className={card + " divide-y divide-slate-100 dark:divide-slate-800"}>
        <h3 className="px-4 py-4 font-bold sm:px-5">보고서 본문</h3>
        {[...sectionOrder].map(([key, sectionTitle]) => {
          if (!(key in sections)) return null;
          const value = sections[key];
          const details = asRecord(value);
          const sectionStatus = typeof details["상태"] === "string" ? details["상태"] : null;
          const links = evidence.filter((link) => link.sectionKey === key).reduce((sum, link) => sum + (link.linkedRecordCount ?? 0), 0);
          return <ReportDisclosure key={key} className="min-w-0 px-4 py-3 sm:px-5"
            title={<>{sectionTitle}{sectionStatus ? <span className="ml-2 font-normal text-slate-600 dark:text-slate-300">{sectionStatus}</span> : null}</>}>
            {() => {
              const unit = details["단위"] === "KRW" || details["단위"] === "원" ? "원" : undefined;
              const collections = key === "salesPaymentSchedule" && Array.isArray(details["저장된 수금 결과"]) ? details["저장된 수금 결과"] : [];
              const collectionRows = collections.map(asRecord);
              const collectionColumns = [...new Set(collectionRows.flatMap(Object.keys))];
              const matchingPeriods = cashflow && cashflow.monthly.length === collectionRows.length
                && details["계산 기록"] === snapshot?.calculationRunId ? cashflow.monthly : undefined;
              const sectionBody = collectionColumns.length ? Object.fromEntries(Object.entries(details).filter(([field]) => field !== "저장된 수금 결과")) : value;
              return <div className="space-y-3 py-3 text-sm leading-6 text-slate-800 dark:text-slate-100">
                {collectionColumns.length ? <>
                  {captured ? <p className="text-slate-600 dark:text-slate-300">원본 사업수지에서 읽은 영업 수입입니다. 주택형별 분양대금 납입 내역은 별도 근거로 확인해야 합니다.</p> : null}
                  <ReportTable title={captured ? "기간별 저장 수입" : "기간별 저장 분양 수금"}
                  columns={["기간", ...collectionColumns.map((column) => labelOverrides[column] ?? column.replace(/^row_(\d+)_(.+)$/, "$2 · 원본 $1행"))]}
                  rows={collectionRows.map((row, index) => [
                    matchingPeriods?.[index]?.period ?? "원본 순서 " + (index + 1),
                    ...collectionColumns.map((column) => formatWon(row[column])),
                  ])} />
                </> : null}
                <SectionValue value={sectionBody} label={sectionTitle} unit={unit} />
                {links > 0 ? <a href="#report-saved-evidence" className="inline-flex items-center gap-1 font-semibold text-blue-800 hover:underline dark:text-blue-200"><Link2 className="h-3.5 w-3.5" aria-hidden="true" /> 저장 근거 {links}건</a> : null}
              </div>;
            }}
          </ReportDisclosure>;
        })}
      </div> : !loading && markdown && !snapshot?.calculationRunId ? <LegacyReport markdown={markdown} /> : null}

      {!loading && markdown ? <ReportDisclosure className={card + " px-4 py-3 text-slate-700 dark:text-slate-200"} title="Markdown 원문 보기">
        {() => <pre className="mt-3 whitespace-pre-wrap break-words rounded-lg bg-slate-50 p-4 text-sm leading-6 text-slate-800 dark:bg-slate-950 dark:text-slate-100">{markdown}</pre>}
      </ReportDisclosure> : null}
    </section>
  );
}

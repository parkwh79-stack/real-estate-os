# PDF Print Layout QA

Updated: 2026-12-03

## Scope

This checklist covers report layout. `/report` is the sample entry; actual
project review uses `/project/[id]/report` and its saved report/export context.

## Implemented Controls

- A4 print page rule: `@page { size: A4; margin: 12mm; }`.
- Report body constrained to printable A4 width through `.report-print-page`.
- Table QA controls:
  - `.report-table { table-layout: fixed; }`
  - repeated table headers via `thead { display: table-header-group; }`
  - row splitting prevention via `tr { break-inside: avoid; }`
  - long-cell wrapping via `overflow-wrap: anywhere`.
- Section QA controls:
  - `.report-section` uses `break-inside: avoid`.
  - approval block uses `.approval-block` and is protected from page splitting.
- The table of contents is forced to a separate printed page through `print:break-after-page`.

## Manual QA Steps

1. Open `/report` in the web app.
2. Click `PDF 저장 / 인쇄`.
3. Set paper to A4.
4. Confirm the cover and table of contents are readable.
5. Confirm wide financial terms and cash flow tables do not clip at the right edge.
6. Confirm table headers repeat if a table moves across pages.
7. Confirm rows are not split mid-line.
8. Confirm the approval block is visible and not split across pages.

## Automated Visual QA & Regression Testing

To verify layout integrity programmatically, the platform includes a **`VisualQAAgent`** (`services/api-server/agents/visual_qa_agent.py`) backed by the high-performance **PyMuPDF (fitz)** rendering engine.

### 1. Structural Verification Rules
The visual agent automatically scans every generated PDF document for layout anomalies:
*   **Page Dimension Validation:** Ensures every page conforms exactly to the **A4 standard** (595.27 x 841.89 points) within a strict rounding tolerance.
*   **Content Overflow Detection:** Scans horizontal and vertical boundaries to verify no text renders outside printable margins (minimum 12mm / 34pt).
*   **Text Collision / Overlap:** Checks Y-coordinate bounding box overlaps to identify colliding lines or crushed paragraphs.
*   **Approval Block Integrity:** Checks for the presence of the signature block (`결재` / `approval`) on the final page, raising a warning if it's missing or detached.
*   **Empty Page Identification:** Counts block elements to detect stray blank pages or page-break policy failures.

### 2. Saved PDF review and formal publication

1. From an orchestration-bound report, select **발행용 PDF 준비**. The API renders
   the existing stored report ID, version and sealed content. The candidate
   becomes a protected export with its own ID, SHA-256 and A4 page count. A new
   candidate without a matching reviewed reference shows **기준 검토 필요**.
2. Download and inspect every page. The screen verifies the downloaded SHA-256
   before enabling the review attestation. A verified human with project review
   and report export permissions confirms the pages and records a reason. The
   configured high-risk step-up policy applies. The server supplies reviewer
   identity, time and scope.
3. The reference receipt lives in create-only private object storage under
   `report-publication/references/v1/`. It points to the saved source PDF and
   includes the renderer revision and page hashes. Scope includes tenant,
   project and applied template revision. Verification reads both the original
   reviewed export and the current saved export, with the same values visible
   after an API restart. The comparison normalizes the fixed report ID and
   version fields only. Body text, individual digits, page dimensions and
   raster content still affect the comparison. A changed layout needs its own
   receipt. Storage errors or a missing or changed reference block approval.
4. The existing PF approval route repeats business readiness checks and binds
   the approved run to the checked PDF, its export ID and the reference receipt
   hash. It compares the run again inside the PostgreSQL write transaction.
   Publication repeats the evidence and PDF checks and binds the same proof to
   the sealed decision package. The report transaction verifies its attached
   file under lock. The official download serves those exact saved bytes and
   supplies the SHA-256 response header. The approval and publication audit
   entries document status separately from the PDF bytes.
5. A published report uses its stored manifest when reopened or downloaded.
   Earlier publication manifests retain their original contract. Existing
   analysis drafts and non-final exports are available through their usual paths.

The browser print checklist and `VisualQAAgent.run_visual_regression` remain
available for local layout development. The local fixture directory does not
participate in the formal publication gate.

The operational acceptance run requires a real reviewer and project evidence
for all claims relied on for the final decision. A layout receipt is part of
that process; approval decisions still use the existing maker-checker workflow.

The PDF writer now uses the correctly named `HYGothic-Medium` CID font and a
FontDescriptor. A raw UTF-16 text-operator check had not caught the previous Korean
glyph fallback; regression coverage now also extracts and renders text with PyMuPDF.
The actual-source six-page comparison draft was visually checked after the fix.
The UCS-2 writer uses a code-point label such as [U+20BB7] for supplementary
characters and the unmapped multiplication X. It renders the won sign as KRW
and the middle-dot separator as a slash for consistent display.
These PDF display substitutions preserve following text and amounts across
readers. The saved report and other export formats retain the source characters.
The first line also reserves space for the Korean font ascender within the
34 pt printable boundary. The permit-delay appendix derives pending dates and
requested amounts for both cases from the frozen calculation used by Excel.
This presentation leaves the sealed report body and the saved result unchanged.

### 첫 실사업 발행 확인 순서

1. 실제 사업의 기준안을 정한다. 보관 원본의 버전·시트·셀과 단위를 검토하고,
   동일한 입력 버전에서 기준 계산을 저장한다. 대출금액·금리·상환순위는 약정서를
   대조한다. 원본에 있는 계획값은 약정 증빙과 구분한다.
2. 전 필지의 편입 범위, PNU, 기준연도 공시지가, 등기·권리제한, 취득·잔금 근거를
   토지 원장과 대사한다. 토지이음 미리보기 결과에는 대표 필지와 공식 열람 출처가
   표시된다. 이 결과만으로 전체 사업부지의 권원·담보·인허가를 확정하지 않는다.
3. 정식 PF 화면에서 저장한 달력 기준 현금흐름을 선택하고 실행한다. 승인 사업수지와
   계산 입력이 일치하며 지급·수금·대금 배분의 출처와 수금 합계가 확인된 실행을
   선택할 수 있다. 실행 상세의 자료 품질·수치 대사·법률 근거·위험 검토를 확인한다.
4. 보고서와 PF 승인 화면을 오갈 때 링크가 같은 저장 실행과 보고서 버전을 열어야
   한다. 요청한 ID를 조회할 수 없으면 안내를 표시하고, 사용자가 다른 실행이나
   보고서를 직접 선택한다.
5. 담당자는 발행용 PDF 전 페이지를 열어 원본·표·출처를 확인하고 검토를 기록한다.
   요청자와 다른 권한 있는 승인 담당자가 PF를 승인한 뒤 발행한다. 공식 파일을
   다시 내려받아 검토 때 기록한 SHA-256과 일치하는지 대조한다.

운영 PostgreSQL에서 정식 PF 실행을 만드는 동기·백그라운드 요청은 권한 확인이 끝난
서버 프로젝트 입력을 고정한다. 요청자와 테넌트는 인증된 실행 주체에서 기록한다.
운영에서는 자료 접수와 정식 실행을 각각 진행한다. 법률 검토, 약정 대조, PDF 검토 및
독립 승인 기준은 발행 단계에서 확인한다.

화면은 프로젝트 권한이 적용된 `GET /projects/{id}/orchestrations/pf-review/cash-flow-bases`
에서 계산의 선택 가능 여부와 검증값을 받는다. 정식 실행의 `cashFlowBasis`는 계산 ID와
입력·결과 SHA-256을 담는다. 서버는 현재 승인 입력과 저장 계산을 대조한 뒤 같은
현금흐름을 재실행한다. 일치한 입력을 PF 구조·상품별 회수 시나리오·스트레스에 사용하며,
프로젝트 IRR은 같은 월별 수금과 지출로 산정한다. 자기자본 배당 근거가 없으면 해당
수익률은 미확인으로 표시한다. 보고서와 발행 패키지는 같은 계산 ID 및 승인 원본 스냅샷을
기록하며, PDF 검증과 별개로 담당자 승인 시 선택 계산과 승인 버전을 다시 확인한다.
새 PF 실행에 기준 계산을 선택하지 않으면 초안, 보고서 미리보기와 PDF 지면 검토를
진행할 수 있다. 승인·발행 단계에서는 선택한 계산의 검증이 필수다. 기존 보관 보고서와
발행본은 계속 조회할 수 있다. 원본 재현과 사용자 가정 계산은 분석용으로 이용할 수 있다.

보고서 화면에서 저장된 PF 실행이 없는 경우 자료 준비와 첫 심사 화면을 연다.
보고서에 PF 실행이 연결돼 있으면 PDF 검증 전에도 그 실행의 심사 화면을 열고
서버가 반환한 준비도 차단 항목을 확인할 수 있다. 해당 실행 상세를 불러오지 못하면
선택 보고서는 계속 읽을 수 있고 재조회할 수 있다. 보고서에 연결된 실행을 확인한
경우에 발행용 PDF 검증과 정식 발행 상태를 다룬다.

저장 보고서의 ‘보고서의 현금흐름 기준’에서 해당 계산을 다시 열고 Excel을 확인한다.
PF 심사 보고서에서는 보고서와 결합된 PF 실행의 계산 ID, 승인 입력 스냅샷 및
해시가 일치해야 연결을 표시한다. 계산 하나를 담은 수동 분석 초안은 자체
CalculationRun으로 연결한다. 연결된 저장 계산을 열면 해당 실행의 표와 차트를
표시하며 조회가 실패해도 다른 실행으로 대체하지 않는다. 검토용 Excel의 범위는
선택된 실행에 대해 서버가 판정한다. PF 발행 검증과 승인은 기존 서버 절차를 따른다.

### 3. Automated validation

The candidate tests cover A4 rendering, a changed report number/version, a
single changed amount and attachment tampering. The reference store tests
cover restarts, identical retries, concurrent writes and tenant isolation. The
publication tests cover first capture, human review, a remaining business
blocker, stale run write, final approval and identical downloaded bytes.

---

## Residual Risk

- Browser print engines differ slightly. Final institution templates should still be sampled in Chrome and Edge before external delivery.
- Real report data can contain longer legal text than the anonymized fixture; long covenant clauses should be reviewed with representative PDFs before production export.
- Structural warnings (such as margin overflows or missing approval blocks) should be actively monitored on the Orchestration Agent's dashboard.

# REALYTICS 문서 지도

Updated: 2026-12-02

## 먼저 읽을 문서

1. 제품 범위와 다음 구현 순서는 한 곳에서 관리한다. [제품 실행 계획](product/realytics-os-next-work-roadmap.md)
2. 사용 가능한 기능과 실제로 확인한 범위를 본다. [현재 구현 현황](product/current-implementation-status.md)
3. 기능별 수정 내용과 검증 결과를 찾는다. [변경 이력](backlog.md)
4. 개발 시 지켜야 할 계산·근거·권한·Agent 실행 계약을 확인한다. [작업 원칙](../AGENTS.md) · [아키텍처](architecture.md)

## 업무별 문서

| 업무 | 문서 |
|---|---|
| 가입·인증과 테넌트 권한 | [운영 로그인 검증](product/live-auth-smoke-runbook.md) · [사용자·테넌트 권한](product/identity-tenant-access-contract.md) |
| 프로젝트 자료 접수와 원본 검토 | [스마트 접수](product/smart-intake.md) · [문서 파싱](product/modular-document-parsing-platform.md) · [프로젝트 화면 데이터](product/workspace-page-data-contract.md) |
| 샘플의 원본 위치·단위·계약 조건 | [샘플 8개 검토와 별도 Term Sheet 4개 식별](product/sample-material-review-2026-10-14.md) |
| 토지 원장·지도·인허가 | [토지 원장](product/land-ledger-import-and-enrichment.md) · [지도](product/map-intelligence.md) · [인허가 근거](product/legal-evidence-package-workflow.md) |
| 사업수지·현금흐름·실행 기록 | [정규 사업수지 입력](product/feasibility-study-v2-schema.md) · [월별 현금흐름](product/cash-flow-engine-agent.md) · [계산 실행](product/calculation-run-registry.md) |
| 법정 비용과 사업 사건일 | [법정 비용 검토](product/realytics-os-next-work-roadmap.md#법정-비용-검토와-실행별-excel-다운로드) · [학교용지부담금 사건일](product/realytics-os-next-work-roadmap.md#학교용지부담금-사건일-파일럿-2026-11-23) |
| 담보 대사·날짜별 금융·인허가 지연 | [담보 목록과 감정평가 필지 대사](product/realytics-os-next-work-roadmap.md#담보-목록감정평가-대상-필지-대사) · [날짜별 금융과 인출 증빙](product/realytics-os-next-work-roadmap.md#인허가-이행과-pf-인출-선행조건) · [인허가 지연 비교](product/realytics-os-next-work-roadmap.md#인허가-지연과-운영자금-부족일-비교) |
| AI 딜룸·6개 Chief Pod·27단계 PF | [Agent 인계](product/agent-interaction-operating-model.md) · [Chief Pod 실행 무결성](product/chief-pod-runtime-integrity.md) |
| 검토 초안·PDF·Word·Excel | [PF 보고서 계약](product/phase-11-pf-review-report.md) · [PDF 시각 검증](product/pdf-print-layout-qa.md) |
| 사용자 화면과 디자인 | [사용자 검토 화면](product/decision-workspace-ui.md) · [디자인 시스템](product/realytics-design-system.md) |
| 배포·저장·백업 | [배포 기록](product/deployment-plan.md) · [PostgreSQL 운영 권한](architecture/postgres-runtime-authority.md) · [운영 인수 기록](product/operating-acceptance-2026-11-09.md) |
| 운영 CLI·MCP | [REALYTICS CLI와 MCP](../services/mcp-server/README.md) |

## 검증 상태 읽기

- 상봉은 원본 사본을 대사하고 운영 프로젝트에서 입력·계산·비교·초안·다운로드·재열기와 백업 복원을 확인했다. [운영 인수 기록](product/operating-acceptance-2026-11-09.md)
- 인허가 지연은 운영 계정과 합성 일정으로 계산·초안·Excel의 실행 ID와 해시가 일치함을 확인했다. 본리동의 날짜별 실물 검증에는 같은 사업의 승인일 증빙, 공사비 지급일 자료와 대출 약정이 필요하다. [검증 범위](product/current-implementation-status.md#법정-비용과-날짜별-금융-2026-12-02)
- PDF 레이아웃 확인 결과는 사람이 검토한 기준 이미지와 이후 생성본의 비교로 기록한다. [PDF 기준 등록과 재비교 절차](product/pdf-print-layout-qa.md)

## 설계와 과거 기록

- 정책과 계약은 소유 기능의 문서에서 관리한다. 도메인 설계의 예정 항목은 제품 실행 계획과 현재 코드에 대조한다. [작업 원칙](../AGENTS.md) · [현행 실행 계획](product/realytics-os-next-work-roadmap.md)
- 2026-10-14 전수 조사와 당시 처리표는 해당 커밋에 보존했다. [문서 조사 기록](https://github.com/parkwh79-stack/real-estate-os/blob/8114d37b0cd3d064ffca0cc6913b056c539c7513/docs/README.md)
- 계획 통합 전 원문과 과거 변경 이력은 저장소에서 읽을 수 있다. [2026-09-28 문서 모음](archive/documentation-baseline-2026-09-28.md) · [이전 변경 이력](archive/backlog-through-2026-09-28.md)

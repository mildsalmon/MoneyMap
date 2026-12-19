# Changelog

All notable changes to MoneyMap are documented in this file.

## Unreleased

- Use **거래 기록** for KRW expenses, income, transfers and principal payments. You can create a missing account without abandoning the entry. The **거래 입력** menu retains splits, tags and other detailed options.
- Choose **월급 등록** on the salary screen to select an unlinked deposit by month, account or amount. Fill the net amount, reuse a previous statement or enter individual earnings and deductions. Review the difference before saving and edit an existing statement directly.
- Move between adjacent months, check dividend amounts before saving, compare balances with last year and convert monthly savings into annual contributions for both compound scenarios. No schema migration is required.

- Start with net worth, a three-month outlook, and the upcoming balance changes for one KRW account. Set a minimum balance on the home screen or try an extra expense without creating a transaction.
- Search **전체 기능** for 28 destinations grouped into six categories, save browser favorites, and follow worked examples and next steps. The [Korean quick guide](docs/first-steps.md) includes local shortcuts.
- Open **지출 달력** directly and keep the selected month when moving to settlement review. The transaction list accepts an optional `month=YYYY-MM` filter so the calendar only loads that month.

- Open **월 배분표** from **월별 급여표** for the month the pay reached your account, even when you earned it in a different month.
- Open **월별 납부 일정** from **할부 관리**. For a manual schedule, choose a payment date and withdrawal account to include the expected outflow in **월간 현금표**. Reloading the schedule keeps the selected month.
- On a phone, **분개 연결** brings the loan editor into view, and the expense calendar keeps refund signs with the amount. In **추가 상환 비교**, you can change **조회 월** without clearing your inputs or results.
- Correct a trade’s time on the same day without losing its settlement date or linked posting. Removing an existing posting link from a trade or dividend now requires confirmation.

- Use **분류별 추이** and **전년 동월 비교** in **자금 흐름** to compare monthly income or expenses by account. Switch between amounts and transaction counts, overlay a three-month moving average, and open the underlying transactions in read-only history.

- Explore **자금 흐름** at `/money-flow`. Compare income and expenses by year or month, expand account groups, and try excluding taxes or counting salary alone. The Sankey shows the difference without assuming where it was saved or borrowed.

- Branch from an active scenario to compare a new assumption with its parent forecast. The child starts at the parent’s projected close and follows subsequent changes to inherited rules and planned transactions.

- Record cash exchanges in **외화 원장** with linked, independently balanced KRW and foreign entries. Confirm the actual debit or credit, quantity, fee, and the date and source of the trade rate. A dated manual valuation shows the priced subtotal and identifies unpriced balances.
- Schema v16 preserves imported expenses. Selecting a historical USD purchase previews both currencies, backs up the ledger, and adds a linked reclassification after reconciliation. The original transaction, postings, and CSV row remain available.

- Enter statement principal, interest and fees for each card installment. Allocate partial payments and refunds to their ledger components, link previously booked charges, and confirm cancelled interest and additional fees for early payoff.
- Schema v15 preserves existing interest-free schedules, allocations and retry receipts. Cash forecasts use unpaid statement amounts as of the projection date.

- Edit settings, add accounts, or reorder rows in independent groups while a save is pending. Moving an account reserves both groups. After a conflict, the settings panel can reload the saved values while keeping your edits.
- Schema v14 records account creation request IDs so retrying a lost response can recover the original account.

- In transaction entry and editing, assign one living category to each expense or income line. Create or rename a category under **생활 분류 관리**. Statistics shows signed income and expense by category for the selected period.
- Schema v13 adds category definitions and posting assignments. Historical expense and income postings appear under **미분류** until explicitly classified. Renaming a category updates its label on existing postings.

- Transaction entry and editing use account availability at the close of the selected Seoul date. In Accounts, open **계정 상태 이력** to see available periods, archive or restore an account from a chosen date, or correct the effective date of a recorded action.
- Schema v12 captures the existing account tree at migration. Earlier dates display **이력 미상** and use current availability for new selections. Existing posting references survive migration and edits.

- Compare a bank or card statement with the actual ledger for one account, currency, and closing date. Inspect the underlying entries or post a balanced adjustment with a reason and counterpart. An earlier edit requires a fresh comparison. Retrying a confirmation returns the original transaction receipt.
- Schema v11 adds receipts for reconciliation confirmations. The migration preserves existing transactions and balances.

## [0.13.0.0] - 2026-11-19

### Added

- Open filtered transaction history from account names in the dashboard, accounts, statistics, and transaction history. Choose whether to include child accounts.
- See each transaction’s direction and the balance immediately after it for the selected account or group. The balance includes earlier transactions outside the displayed period.

### Changed

- Use the violet dashboard to check net worth, monthly cash flow, account balances, and projections, or jump to a new transaction and recurring rules.
- Dashboard totals and forecasts use won-denominated transactions and rules. A foreign posting or account excludes the entire transaction. History keeps the original currency.
- Large cash-flow and balance totals retain every won. The dashboard identifies any curve that exceeds the chart’s exact numeric range.
- Schema v9 builds a balance history from existing postings during migration. Backdated entries, edits, and deletions update the later balances in the same transaction. The dashboard reads balances, postings, and tags in batches.
- Schema v10 speeds up backdated entries by summing their postings once per account and currency before updating later balances.
- Select deposit or overdraft use with larger touch targets when entering an opening balance on mobile.

## [0.12.0.0] - 2026-11-05

### Added
- Explore income, expenses, assets, liabilities, and net worth for a chosen period on a dedicated statistics page, with monthly trends and exact amounts by account group.
- Apply date presets or custom dates, return to the same period through browser history, and retry failed queries without losing the applied criteria.
- Read historical totals including archived accounts, refunds, and overdrafts while keeping transfers, card principal repayments, and opening capital separate from income and expenses.

### Changed
- Make the statistics scope explicit: posted actual-ledger KRW transactions only, current account hierarchy, and whole-transaction exclusion when a posting or account uses another currency. Report totals that exceed exact integer limits as errors instead of rounded amounts.

## [0.11.1.0] - 2026-10-25

### Fixed
- Keep the actual net-worth curve visible through the current reporting day even when no transaction occurred that day, without creating a ledger entry.
- Show values in projection tables and tooltips only within each series' reported period, so a shorter scenario does not appear to continue beyond its forecast endpoint.
- Keep overlapping endpoint labels inside the chart when several series end near the lowest balance.

## [0.11.0.0] - 2026-10-25

### Changed
- Search and reuse existing tags while entering or editing a transaction, select several tags, and create new names from the same field. Remove selected tags directly from their chips.
- Navigate tag choices with the keyboard, retain drafts when closing the list, and use the picker on narrow screens with readable wrapping and touch controls. Show the 20-tag and 50-character limits explicitly.

### Fixed
- Prevent tag selection during Korean input composition from submitting a transaction, and preserve tags edited for the next transaction while an earlier save is pending.
- Treat canonically equivalent Unicode tag names as duplicates in the picker while retaining the existing server validation contract.

## [0.10.0.0] - 2026-10-24

### Added
- Register a new interest-free KRW installment purchase with a preview of its monthly principal schedule, including month-end dates and final-payment rounding.
- Link actual payments and refunds across installment rows, track remaining principal and expected completion, adjust unpaid due dates, and remove a schedule while retaining the purchase transaction.
- Include outstanding installment principal in cash forecasts without counting the purchase expense again. Resolve overlap with recurring card bills explicitly and see warnings for overdue or unconfirmed amounts.
- Edit actual recurring rules without deleting them: change description, accounts, KRW amount, monthly/weekly schedule, and start/end dates while preserving rule identity, materialization progress, and existing transactions.
- Keep drafts through conflicts and failed saves, compare the latest rule before retrying, and check uncertain save outcomes without automatically resending. Restore keyboard focus and support mobile editing.

### Changed
- Upgrade the local database to schema v8 with a pre-migration backup. Purchases and linked payment/refund transactions are protected from edits or deletion until their installment links are removed.
- Actual rule updates now require the latest `edit_token` in `If-Match`. Missing preconditions return 428; changed rule content or processing dates return 409. Existing API clients must fetch a fresh token before updating.
- Explain that new conditions apply to unprocessed dates, including pending past dates, and flow through to baseline and live-additive scenario forecasts.

### Fixed
- Retry uncertain installment saves safely after a lost response, timeout, or reload, using the same saved request to avoid duplicate purchases or allocations.
- Keep purchases made after a historical forecast date out of that forecast’s shared card-bill coverage checks.
- Delete a recurring card bill while retaining its linked actual installment payment; detach only the rule reference and keep the payment protected.
- Reject archived accounts and accounts with a currency different from the rule inside the same write transaction. Refuse to convert non-KRW rules silently during editing.

## [0.9.0.0] - 2026-10-04

### Added
- Find transactions by recent calendar month, this month, last month, or explicit dates and tags, with 100-row previous/next pages instead of loading the entire ledger.
- Keep the applied period, tag, page, draft filters, scroll position, and focus when returning from transaction editing. Retry failed queries and tag loading independently.

### Fixed
- Preserve the latest filter draft through repeated edit/back navigation, and keep pending or uncertain deletion protection when navigating away and returning. Apply the deletion timeout only to transaction history.

## [0.8.5.0] - 2026-10-03

### Changed
- Separate dashboard balances into asset and liability tables, grouped by the saved account hierarchy and order. Show nested account paths and subtotals for active accounts without double-counting parent balances.
- Keep overdrawn accounts in the liability table, hide empty groups, and preserve archived balances in the explicitly labeled total net worth.

## [0.8.4.0] - 2026-10-03

### Added
- Load five more recent inputs at a time from the transaction input screen. Keep the existing list on read failures, offer retry, show the end of the list, and reset to the latest five after saving or undoing.

## [0.8.3.0] - 2026-09-27

### Changed
- Show every expense account with activity this month on the dashboard instead of only the top five. Keep descending net expense totals, including archived accounts and zero or negative totals after refunds, and rename the table to ‘이번 달 지출’.

## [0.8.2.0] - 2026-09-21

### Changed
- Hide archived accounts from the dashboard balance list regardless of remaining balance. Keep them in total net worth and label that total explicitly; show account rows only after their active status is known.

## [0.8.1.0] - 2026-09-21

### Fixed
- Reapply the last account pair when changing a transaction item or entering the next transaction after saving. Preserve each manually selected side and keep existing selections when no usable recommendation is available.
- Prevent saving stale automatic accounts while recall is pending; end the wait after five seconds with an explicit read-only retry.
- Keep draft account selections unchanged when undoing a saved transaction, including after leaving and returning to the input screen.
- Describe unchanged automatic accounts accurately instead of claiming they were manually selected.

## [0.7.0.0] - 2026-09-13

### Added
- Edit a transaction in place from history, including imported transactions, generated rule occurrences, opening balances, split postings, multiline memos and tags. Preserve transaction/posting identity and original import provenance.
- Detect stale transaction edits and resolve uncertain saves without replaying the write. Keep drafts on failure, protect unsaved navigation, and restore the history tag filter, scroll and focus.
- Reorder sibling accounts with desktop drag handles or accessible up/down buttons, with immediate saving and a latest-change undo. The saved order is shared by account trees and rule account pickers.
- Recover uncertain account-order saves from the server and keep a persistent retry action when confirmation is unavailable, without changing transactions or balances.
- Attach several reusable tags to a transaction, select existing tags during entry, and display or filter them in transaction history.
- Import the reviewed legacy CSV one source row at a time with source-file fingerprinting, row-level provenance, dry-run reconciliation, and duplicate prevention.
- Add the approved detailed expense hierarchy, including rental-car costs, housing, travel, health, clothing, personal care, education, digital tools, taxes, insurance, and financial costs.

### Changed
- Share the transaction form between creation and editing. Changing an item or receiving an unavailable/failed account suggestion no longer clears selected accounts; suggestions fill empty sides only. Editing never invokes account recall.
- Keep zero-valued legacy opening-balance placeholders readable without allowing new zero-valued transaction input.
- Preserve refunds and settlements as independent source transactions instead of inferring or merging relationships during import.
- Restore `OK저축은행` as an everyday bank account, keep `한마을아파트` as an independent top-level asset, and group `갚을돈` under personal debt during legacy import.
- Keep legacy USD purchases in their original expense account until the ledger can preserve both foreign-currency units and their KRW valuation.
- Remove the unused `외화 > USD` leaf account from the standard account seed while multi-currency support remains deferred.

### Migration
- Schema version 6 adds opaque transaction edit revisions, writer-invalidation triggers and minimal request-result receipts. Existing ledgers use the backup/rollback upgrade path at startup; no historical transaction amounts or import provenance are rewritten by this migration.
- Backed up the empty pre-import ledger and imported 7,677 transactions with 15,354 balanced postings from the reviewed CSV. The two Lotte cards remain separate accounts.

### Fixed
- Keep reusable tag checkboxes compact, with readable wrapping labels and mobile-sized click targets in both transaction forms.
- Verify malformed import inputs, classification precedence, complete rollback and restorable backups with isolated synthetic-data checks.
- Preserve edited split postings when reimporting the same CSV, including runs mixing existing and newly imported rows.
- Keep private memo corrections in ignored, source-hash-scoped local configuration instead of publishable source code. Existing ledger memos and raw import provenance are unchanged.
- Apply the transaction request-body limit to edit and result-confirmation endpoints; rejected saves retain an editable draft.
- Reject expense, income and equity targets when moving a legacy zero opening balance.
- Report account recall only for sides filled by the current lookup, restore the actual history scroll container, wrap long conflict memos on mobile, and ignore equivalent amount formatting in dirty checks and mode changes.

## [0.6.0.0] - 2026-09-05

### Added
- Select debit and credit accounts directly from searchable account trees. Recall only the last saved account pair for an item, preserving manual choices and leaving date, amount, and memo unchanged.
- Add optional multiline transaction memos, with text-only viewing in transaction history.
- Keep split entries in the same draft, block incomplete rows, and fill a debt repayment amount only on explicit request.

### Changed
- Replace transaction type tabs and account dropdowns with fixed debit/credit columns; stack them on mobile with a sticky selection summary and bottom save action.
- Migrate transaction provenance and normalized item keys with the existing backup/rollback workflow. Older ambiguous records require confirmation; rule-generated and opening-balance transactions are excluded from recall.
- Keep new edits when a save finishes late, share an identical pending save across screen re-entry, and clear amount and memo only when the submitted draft is unchanged.
- Create opening balances only through the dedicated account action while continuing to recognize existing opening-balance records.

### Fixed
- Keep save confirmation and undo visible above the mobile save bar, including very long item names in basic and split entries.
- Distinguish identically named accounts with their full paths in older-record confirmation and split entries, and keep memo text consistent with the rest of the form.
- Preserve explicit account choices during delayed lookups, clear stale automatic choices after lookup failures, and retain actionable feedback when undo fails.
- Reject system-account postings, boolean amounts, unsafe totals, excessive split rows, and oversized descriptions, memos, or transaction requests before they can reach the ledger.

## [0.5.0.0] - 2026-09-05

### Added
- Choose which asset accounts count as immediately available cash from account settings.
- Switch scenario overviews between net worth and cash balance over 3, 6, or 12 months.
- Compare the first cash shortage, its duration and contributing items, and the largest shortfall for the baseline and scenario.

### Changed
- Keep existing and seeded accounts out of cash calculations until explicitly selected; show a settings link when no cash accounts are configured.
- Require deselecting a cash account before archiving it or turning it into a group, including by adding children.
- Back up existing ledgers before adding cash settings, and preserve cash selections during account renaming and moves.

## [0.4.0.0] - 2026-09-05

### Added
- Duplicate an active scenario with a new name, description, and start date, including its own recurring rules and planned transactions.
- Create, edit, and delete one-time planned transactions from the assumptions tab, including transactions with multiple postings.

### Changed
- Show every conflicting transaction when a duplicate's start date would exclude planned activity, so users can choose another date without losing data.
- Preserve planned transaction identities during edits and retain transactions outside the selected projection period.
- Keep drafts after conflicts, require an explicit retry with the latest version, and lock information controls while duplication is pending.

### Fixed
- Reject foreign-currency planned transactions and non-KRW accounts instead of treating their amounts as won in projections.
- Keep the current page when a planned transaction or duplication request finishes after navigation.

## [0.3.0.0] - 2026-09-05

### Added
- Create scenarios with names, descriptions, and dedicated overview, assumptions, and information pages; open them directly and navigate with browser history.
- Compare baseline and scenario net worth over 3, 6, or 12 months, with monthly income and expense bars and exact values in tables.
- Edit scenario-only recurring rules, archive and restore scenarios, and permanently delete archived scenarios after reviewing their affected records.
- Resolve older copied rules explicitly before switching an existing scenario to live assumptions, with recovery backups before migration.

### Changed
- New scenarios inherit the latest actual rules and add their own assumptions without copying rules. Archived scenarios remain read-only and recalculate from the latest actual ledger.
- Start projections from the actual ledger's closing balance on the selected date and project from the next day, using registered assumptions without inferred spending averages. Unconverted legacy scenarios retain their previous dashboard calculation.
- Use consistent read snapshots and batched queries for scenario projections; check query counts and release-to-release performance in CI.
- Cancel outdated screen queries and show explicit loading, failure, retry, and empty states while retaining editing drafts.

### Fixed
- Keep scenario mutations atomic and reject stale versions, cross-scenario writes, and stale deletion confirmations. Deleted scenario identities cannot be reused by a new scenario.
- Preserve keyboard focus and drafts after conflicts, require a second confirmation when deletion impact changes, and correctly distinguish dialog padding from its backdrop.
- Preserve the selected ledger date in chart tables across time zones and avoid reloading a scenario after successful deletion.
- Keep the current page and editing draft when a scenario creation or update finishes after navigating away, and prevent unsaved rule edits during a pending save.
- Avoid repeated transaction queries and spending calculations when comparing several unconverted legacy scenarios.

## [0.2.0.0] - 2026-09-05

### Added
- Create a verified recovery copy before upgrading an existing ledger, independently of daily backups. Upgrades stop before changing data when backup verification fails.
- Verify ledger upgrades, rollback, concurrent requests, and existing browser workflows in automated CI.

### Changed
- Keep ledger reads responsive while another request writes, with each balance or projection response reading one consistent snapshot.
- Return structured application errors with complete conflict and retry context while preserving standard request-validation responses.
- Separate account, transaction, rule, scenario, and reporting interfaces without changing the existing screens or copy-on-fork calculations.

### Fixed
- Roll back the entire scenario creation when copying any of its rules fails.
- Preserve automatic-generation progress when a recurring rule is edited concurrently, preventing duplicate generated transactions.
- Lock rules before automatic transaction planning so concurrent edits cannot post a stale plan.
- Roll back failed ledger schema changes together with their migration version, and apply each pending migration only once during simultaneous startup.

## [0.1.0.0] - 2026-08-23

### Added
- Rename accounts and mark eligible asset accounts as reversible overdraft accounts without breaking existing transactions or recurring rules.
- Record deposit or overdraft-used opening balances explicitly, undo them from the account row, and report active overdraft usage as `부채 · 마이너스 사용 중` on the Dashboard.
- Move an existing account to another active group of the same type without changing its ID, transactions, recurring-rule references, opening balance, or raw balance.
- Edit an account's name, parent group, and overdraft state through one atomic, optimistic-concurrency-protected settings request.
- Preserve account drafts on duplicate-name and stale-version errors, restore focus after successful saves, and expose only restore for archived accounts.
- Start a transaction directly from an empty History view instead of leaving the screen without a next action.
- Configure Playwright frontend/backend ports and the frontend API base with `MONEYMAP_E2E_FRONTEND_PORT`, `MONEYMAP_E2E_BACKEND_PORT`, and `MONEYMAP_E2E_API_BASE`.

### Changed
- Persist sibling display order with `accounts.position`; new and moved accounts now appear last in their target sibling group and keep that order across rename, archive/restore, restart, and standard reseeding.
- Backfill legacy sibling positions by account creation ID. Existing accounts may therefore change once from alphabetical display order to historical creation order on upgrade.
- Load account balances and opening-balance status independently so one failed read does not disable unrelated account work, and keep existing rows visible with a retry action when a refresh fails.
- Make the account ledger and dashboard responsive, raise small-text contrast to WCAG AA, restore heading and form-label hierarchy, enlarge mobile touch targets, and present reversible archive actions with neutral styling.
- Run the shared-database Playwright suite with one worker and a port-scoped temporary database.
- Keep project guidance, design decisions, and test commands usable from a clean checkout without depending on ignored local memory files.

### Fixed
- Prevent overdraft accounts from becoming groups or gaining children, including writes that reach SQLite without using the API.
- Recognize opening balances only when they have the exact balanced two-posting structure and use the named system opening account.
- Prevent recurring rules from using system accounts while preserving legacy rules until their generated transactions are removed.
- Prevent a recurring-rule-backed leaf account from being converted into a group, keeping the canonical `placeholder OR has children` non-postable invariant across current tree mutation paths.
- Wait for dashboard data before checking responsive layout so the E2E suite does not measure the transient onboarding state.

# Архитектурный план и структура Phase 11 (`docs/drafts/phase-11-outline.md`)

Данный документ фиксирует архитектурный контур **Phase 11** для `zen-jedi/skills` (`lcb`) на базе `6fa79f7` (`spec-frozen`) и решений владельца, записанных в `docs/FOLLOWUPS.md:240` после многоагентного аудита внешнего отчёта (`1e45bd2`) и декабрьских прогонов Фаз 3/5.

---

## 1. Зафиксированные решения владельца (`D1–D4`) и инварианты расширяемости

1. **D1 — Единый инвариант активного скоупа (`legacy` без `.lcb-policy.json`):**
   - Всякий раз, когда в репозитории активен `.lcb/scope.json` (или `<git-dir>/lcb/scope.json`), `triage` не вправе снимать `stop_for_human`, расширять `allowed_paths` или сбрасывать `locked_test_paths`, а `guard` не вправе пропускать тривиальные/пустые оракулы — **даже если в проекте ещё нет `.lcb-policy.json`**.
   - Режим без политики **и без активного скоупа** остаётся pass-through, чтобы сохранить совместимость замороженных контрактов (`tests/acceptance/phase0/test_u11_scope_tamper.py:82`, `tests/acceptance/phase8/test_u2_host_receipt.py:582`, `tests/acceptance/phase10/test_u6_host_review_replay.py:115`), пока владелец не введёт обязательную политику отдельной фазой.
2. **D2 — Предварительное пакетное обновление замороженного контура (`P11.U0`, сдвиг `tag: spec-frozen`):**
   - До запуска рабочих юнитов Phase 11 владелец выполняет один сервисный коммит, синхронизирующий замороженные тесты и инфраструктуру с фактическим состоянием `6fa79f7` + Python 3.11/3.14.
3. **D3 — Расширяемость: `7` ортогональных скиллов + `stdlib-only` CLI + плоские модули `scripts/lib/*.py` + плагинные `profiles/`:**
   - Каноническая поверхность скиллов расширяется с `4` до **`7` ортогональных `SKILL.md`** (внутри выбранного диапазона 6–9), переносящих пофазовую оркестрацию жизненного цикла в промпты при строгом соблюдении 245-символьного окна ZCode и обязательного `"Do NOT use for..."` фильтра.
   - Инженерная декомпозиция крупных модулей (`ground.py` 2 922, `guard.py` 2 433, `triage.py` 2 184, `pack.py` 1 957, `git_ops.py` 1 108 строк) выполняется **только плоско в `scripts/lib/*.py`** через выделение когезивных хелперов и фасадных ре-экспортов (по образцу `P1.U1` `shell_guard.py`). Вложенные подпакеты запрещены, пока `scripts/lib/pack.py` (`lib_dir.glob("*.py")` и `_discover_cli_subcommands`), `scripts/lib/project_cli.py:checker_paths` и замороженные тесты завязаны на плоские пути.
   - `scripts/**/*.py` остаётся строго **Python 3 `stdlib-only`** (`tests/unit/test_git_ops.py:330`), а `scripts/lib/guard.py` сохраняет **`+0` чистых строк** (`<= 2433 / 2700`). Новые доменные стеки выносятся в изолированные `profiles/`.
4. **D4 — Первоклассная матрица хост-адаптеров и честный статус остальных:**
   - Первоклассными хостами с обязательными E2E-тестами в чужом репозитории закрепляются **Antigravity**, **Claude Code** и **headless OpenCode 2.4 HTTP-драйвер (`scripts/lib/opencode.py`)**.
   - Непроверенные или сломанные интерактивные обёртки (`opencode` V1-плагин на 2.x, `gemini` с постфактум `BeforeTool` и без `AfterAgent`, `zcode`, `codex`) честно маркируются `"unverified"` в `scripts/lib/pack.py` до их выделенных юнитов.

---

## 2. Матрица 7 ортогональных скиллов (`4 -> 7`) и защита от коллизий в 245 символах

Опыт `tests/scenarios/results/discovery.jsonl` показал, что даже 4 скилла с длинными (322–387 знаков) описаниями давали лишь `13/16` (`81.25%`) точного одиночного попадания (главным образом из-за `lcb-triage-gate` `2/4 = 50%`). При 7 скиллах число парных границ различения $N(N-1)/2$ растёт с `6` до **`21`**. Чтобы удержать `>=85%` exact match внутри `<=245` символов на `description`, каждый скилл проектируется вокруг **строго непересекающейся фазы и типа действия**:

| # | Скилл (`skills/lcb-*/SKILL.md`) | Фаза / Триггер срабатывания (`When to use`) | Жёсткий фильтр отсечения (`Do NOT use for...`) | Ключевые опоры на `lcb.py` и фазовая логика в промпте |
|---:|---|---|---|---|
| 1 | `lcb-spec-plan` *(новый)* | До кода: неоднозначное ТЗ, снятие TBD интервью «1 вопрос за раз», разметка `two_way` vs `one_way` и волн `<=10` файлов | Не для правок существующего кода, багов или рефакторинга | `project spec-check`, `goldfish align-pack`, `project slice --spec`; разделение `Expand -> Migrate -> Contract` |
| 2 | `lcb-triage-gate` *(обновлённый)* | Перед правкой **существующего** кода с неизвестным радиусом поражения: расчёт fan-in, стоп-критериев и выбор `Lane` | Не для greenfield с нуля, не для отладки гонок и не для уже разбитых волн | `lcb.py triage` (вкл. single-pkg `fan_in` и `door_kind`), `scope` / SSH `--approval`; узкий фильтр снимает прежний 50% конфликт с `characterize-refactor` |
| 3 | `lcb-greenfield-build` *(новый)* | Реализация `0 -> 1 -> N` по уже утверждённому `project_spec` / пустому каталогу с волнами `<=10` файлов | Не для переписывания легаси, багфикса гонок или doc-ratchet | `project init/check/build/accept --spec`, `run start/resume`, однонаправленные границы слоёв, строгие типы и `CHECK`/`UNIQUE` инварианты БД |
| 4 | `lcb-characterize-refactor` *(обновлённый)* | Переписывание/экстракция **легаси** или хрупких модулей с риском регрессий: сначала тесты, потом рефакторинг | Не для новых фич с нуля, не для state-багов и не для смены поведения | Пофазовый цикл: `Char Tests + Lint + prove-test + Commit 1 + scope lock-tests` → `Extract Wave <=10 + Verify + Commit 2`; `QUIRKS.md`; `code mode` (кодемод при `>5` однотипных файлах) |
| 5 | `lcb-state-audit` *(обновлённый)* | Отладка и починка гонок, частичного teardown или `>=3` связанных состояний в `>=2` файлах | Не для одиночных линейных багов, рефакторинга и read-only ревью | 8 линз состояний (`impossible`, `unchecked`, `unhandled`, `stuck`, `event order`, `stale copies`, `lifecycle`, `stored state`), `Leave As-Is`, `<3s` репро + `prove-test`, `goldfish pack --no-scope` |
| 6 | `lcb-deep-review` *(новый, read-only)* | Автономное **read-only** ревью PR/подсистемы без редактирования кода: проверка инвариантов и контракта | Никогда не для правки кода, починки багов или создания файлов | `review start/discover/check/packet/report`, `ground --assumptions` (`#print axioms`), двухосевой вердикт `Standards vs Spec`, блок `Merge Danger`, строго `<=2` раунда, отделение `unverified_extra` |
| 7 | `lcb-harness-ratchet` *(обновлённый)* | После багов/откатов/аудита: перевод ручных правил в детерминированные сенсоры, тесты, CI и контроль doc-бюджета | Не для продуктовых фич, отладки runtime и ревью PR | Перевёрнутая пирамида проверок (архитектура/типы -> тест/линтер -> CI -> хук -> доки), `ground --diff --check-links`, удержание `>=5%` headroom |

**Обязательный протокол валидации `4 -> 7` (выполняется в `P11.U5`):**
- Синхронно обновляются `README.md` (`## Skills`), `tests/scenarios/test_scenarios.yaml` (`>=2` позитивных + `>=2` негативных триггера на каждый из 7 скиллов, включая кросс-граничные ловушки между соседними фазами), `tests/scenarios/tasks.json` и `tests/unit/test_scenarios_yaml.py` (`skills_checked == 7`, лимит `description <= 245` с `"Do NOT use for"`).
- После обновления запускается реальный прогон `--discovery` (цель: **`100%` positive recall, `>=85%` exact single-skill match, `0%` negative FPR**); при попадании пары в коллизию правятся формулировки `description` до разморозки приёмки.

---

## 3. Поюнитная декомпозиция Phase 11 (`P11.U0` + `P11.U1`..`P11.U7`)

Каждый юнит проектируется под правило одной сессии из `CLAUDE.md:10`, удерживает **`+0` чистых строк в `scripts/lib/guard.py`**, максимальную дизъюнктность `May touch` и собственный файл приёмки в `docs/drafts/acceptance/phase11/` (создаётся при детальной проработке).

### `P11.U0` — Пакетное обновление замороженного контура владельцем (Owner-Only Precondition, `D2`)

- **Закрывает:** `FOLLOWUPS.md` строки `200, 205, 208, 210, 213, 237`.
- **Затрагиваемые замороженные/связанные файлы:** `.claude/hooks/stop_check.py`, `tests/acceptance/phase10/test_u3_p9_hardening.py:762`, синхронизация тега `spec-frozen` с коммитом `3ac5fc9` (`tests/acceptance/phase10/test_u1_doc_ratchet.py:108`), `scripts/lib/project_cli.py:checker_paths`, `tests/acceptance/phase9/p9_helpers.py` (`Owner.pin`), `tests/scenarios/release_matrix/review_cells.py:151`.
- **Контракт:**
  1. В `.claude/hooks/stop_check.py` предпочитать `.venv/bin/python` (если присутствует), чтобы обойти отказ `pip install` по PEP 668 на системном Python 3.14, и ограничить воркеры pytest до `min(os.cpu_count() or 1, 8)` (с переопределением `LCB_STOP_PYTEST_WORKERS`).
  2. В `tests/acceptance/phase10/test_u3_p9_hardening.py:762` запускать `hook-claude-pretool` с `env=clean_env(...)` без унаследованного `CLAUDE_PROJECT_DIR`.
  3. Добавить `scripts/lib/alignment.py` и `schemas/alignment_review.schema.json` в `scripts/lib/project_cli.py:checker_paths` и синхронизировать `Owner.pin` в `tests/acceptance/phase9/p9_helpers.py`.
  4. В `tests/scenarios/release_matrix/review_cells.py:151` явно учитывать разделение `findings` и `unverified_extra` после `P10.U7`.
  5. Переставить `git tag -f spec-frozen` на завершающий owner-коммит и подтвердить зелёный Stop-хук.

### `P11.U1` — Инвариант активного скоупа, закрытие `conftest` partial-skip в CI и фикс `compute_tree_hash`

- **Закрывает:** Решение `D1` + дефекты `D1`, `D5a`, `D5b`, `D5c` (`docs/FOLLOWUPS.md:215`, `:218`, `:219`, `:223`, `:224`, `:238`).
- **Зависимости:** `P11.U0`.
- **May touch:** новый плоский модуль `scope_rules.py (в scripts/lib/)`, `scripts/lib/triage.py`, `scripts/lib/guard.py` (`+0` чистых строк — перенос в `scope_rules.py`), `scripts/lib/worktree.py`, `scripts/lib/ci_guard.py`, `scripts/lib/git_ops.py`, `tests/unit/test_scope_lock.py`, новые unit-тесты.
- **Контракт:**
  1. **Единый инвариант активного скоупа (`D1`):** вынести `_validate_scope` (включая проверку enum `lane` и `max_nontest_files >= 0`), общий `_commands_match` (разворачивающий `bash -c` / `sh -c` как для `guard.py`, так и для `worktree.py`) и блокировку повторного `triage` при активном `scope.json` в новый плоский `scope_rules.py`. При активном `.lcb/scope.json` запрещено снимать `stop_for_human`, ослаблять `locked_test_paths` и засчитывать тривиальные оракулы вне `locked_tests` (если `scope.verification_cmd` не задан) даже без `.lcb-policy.json`; без политики и без скоупа поведение остаётся pass-through.
  2. **Закрытие `conftest.py` partial-skip в CI:** в `scripts/lib/ci_guard.py:361` требовать, чтобы все (`all`, а не `any`) ожидаемые тесты в каждом заблокированном файле были именно выполнены (`executed`), а не просто присутствовали в `reported` как `skipped`.
  3. **Фикс `compute_tree_hash`:** в `scripts/lib/git_ops.py:compute_tree_hash` во временном индексе делать `git add -A` (без `:!.lcb`), затем `git rm -r --cached --ignore-unmatch -- .lcb`, затем `git write-tree` — исключая падение `rc=1` при `.lcb/`, который раньше был закоммичен, а позже добавлен в `.gitignore`.
- **Приёмка (`docs/drafts/acceptance/phase11/test_u1_*.py`):** 13 раскладок `.gitignore` (включая `tracked_then_ignored`) зелёные; `conftest.py` со скипом 1 из 2 тестов в locked-файле даёт `guard --mode ci --run-verify` `exit 3`; `worktree land-check` принимает `bash -c` квитанцию; повторный `triage` без политики при активном `stop_for_human` даёт `exit 3`; репо без скоупа и без политики сохраняет `verify -- true` `exit 0`. Мутант-контроль: откат проверки `all` обратно на `any` в `ci_guard.py` роняет тест.

### `P11.U2` — `[id]`-глобы, полиглотный `is_test_path`, однопакетный `fan-in` + `door_kind` и пробелы `ground.py`

- **Закрывает:** Дефекты `D3`, `D4`, `D6a–c`, `D7` (`docs/FOLLOWUPS.md:221`, `:222`, `:225`, `:226`, `:227`, `:228`).
- **Зависимости:** Независим (предпочтительно после `P11.U1`).
- **May touch:** `scripts/lib/triage.py`, `scripts/lib/sandbox.py`, `scripts/lib/git_ops.py`, `scripts/lib/ground.py`, новый плоский модуль `ground_links.py (в scripts/lib/)`, `schemas/triage_result.schema.json`, `tests/unit/`.
- **Контракт:**
  1. В `scripts/lib/triage.py:_matches_glob` до regex-компиляции проверять точное совпадение пути и корректно экранировать литеральные `[id]` / `[...slug]` / `[]` (с учётом `scripts/lib/sandbox.py`); проверить, чтобы существующий тест `tests/unit/test_git_ops.py:185` не нарушался при расширении `is_test_path` (`test/`, `spec/`, `__mocks__/`, `*.type-test.*` с проверкой имени/контекста теста и `scripts/lib/weakened_tests.py:652`).
  2. В `scripts/lib/triage.py:1186` для однопакетных проектов измерять внутренний `fan_in` на публичные entrypoints (экспорты, роуты, схемы OpenAPI/SQL/Proto, `__init__.py`) и добавить в `triage_result.schema.json` аддитивное поле `door_kind` (`two_way | one_way`) с рекомендацией `Expand -> Migrate -> Contract` для `one_way`.
  3. В `scripts/lib/ground.py` (вынеся парсинг Markdown-ссылок в новый плоский `ground_links.py`) поддержать одноуровневые TS `export * from '...'` с защитой от циклов, Python `__init__.py` реэкспорты без `__all__`, сбалансированные скобки `docs/foo(1).md` и reference-ссылки `[text][ref]`.
- **Приёмка (`docs/drafts/acceptance/phase11/test_u2_*.py`):** `app/users/[id]/page.tsx` проходит `--allowed-paths` и `triage --targets`; `src/test/java/FooTest.java` и `a.type-test.ts` не сжигают лимит 10 файлов, а `src/commands/test/run.ts` остаётся `False`; однопакетный модуль с 6 импортёрами триггерит `public_api_or_migration_seam` и `door_kind`; `ground --diff` и `--check-links` ловят битую `[g]: missing.md` и не ломаются на `export *` / `foo(1).md`.

### `P11.U3` — Механическое доказательство силы brownfield-тестов (`lcb.py prove-test`)

- **Закрывает:** Пробел отчёта в `Разделе 3.3` (связка между greenfield `P9.U4` positive-RED и статическим `weakened_tests.py`), а также `D5a` по тривиальным тестам до блокировки.
- **Зависимости:** `P11.U1`.
- **May touch:** новый плоский модуль `prove_test.py (в scripts/lib/)`, `scripts/lcb.py`, новая схема `prove_receipt.schema.json (в schemas/)`, `README.md`, `SUPPORT.md`, `scripts/lib/README.md` (в рамках потолка `8700` слов).
- **Контракт:**
  - Новая подкоманда `lcb.py prove-test --test <path> -- <cmd>` (разрешённая политикой при её наличии) во временном `git worktree` откатывает не-тестовые продуктовые изменения к `base_ref`, запускает тест и проверяет: (1) падение на старом коде именно по `AssertionError` / провалу теста, а **не** из-за `ImportError` / `SyntaxError` / `collected 0 items`; (2) `exit 0` на текущем дереве с `tests_executed >= 1`; (3) выпуск квитанции `.lcb/prove_receipt.json`, привязанной к `tree_hash`.
  - Синхронное обновление `README.md` (`14` схем, `14` подкоманд) и `SUPPORT.md` для прохождения `validate --strict` (`P10.U1`).
- **Приёмка (`docs/drafts/acceptance/phase11/test_u3_*.py`):** пустой тест (`assert True`) и тест с `ImportError` получают вердикт `UNPROVEN` (`exit 3`); реальный регрессионный/характеризационный тест на баг/изменение получает `PROVEN` (`exit 0`) и валидную квитанцию, привязанную к текущему `tree_hash`.

### `P11.U4` — Первоклассная конформность `Antigravity` + `Claude` + `OpenCode 2.4` HTTP и честный `pack.py`

- **Закрывает:** Решение `D4` + дефекты `D8a`, `D8c`, `D8d`, `D9a–d` (`docs/FOLLOWUPS.md:229`, `:230`, `:231`, `:233`, `:234`).
- **Зависимости:** `P11.U0`.
- **May touch:** `adapters/antigravity/hooks.json`, `adapters/antigravity/README.md`, `adapters/opencode/README.md`, `adapters/gemini/README.md`, `adapters/README.md`, `scripts/lib/pack.py`, новый плоский модуль `pack_validate.py (в scripts/lib/)` (разгрузка монолита `pack.py` на 1 957 строк).
- **Контракт:**
  1. Исправить `adapters/antigravity/hooks.json` и упаковку `--target antigravity` в `scripts/lib/pack.py` так, чтобы хуки `hook-pretool` / `hook-stop` надёжно находили `scripts/lcb.py` из бандла или через fallback-цепочку в **любом чужом целевом репозитории** без копирования `scripts/` в сам проект. Добавить регрессионный E2E-тест на чужом репо.
  2. Привести `scripts/lib/pack.py:_KEBAB_RE` к спецификации `agentskills.io` (`^[a-z0-9]+(?:-[a-z0-9]+)*$`), снизить `_DESC_STRICT_LEN` до `245`, убрать ложные срабатывания `_WORKFLOW_LEAK_RE` на триггерную фразу `"after running benchmarks"`.
  3. Обновить `_UNVERIFIED_TARGETS` в `scripts/lib/pack.py` так, чтобы `codex`, `zcode`, `gemini` и интерактивный плагин `opencode` (OpenCode 2.x) честно имели статус `"unverified"` (а `adapters/opencode/README.md` явно отделял рабочий Phase 5 HTTP-клиент `scripts/lib/opencode.py` на 2.4.3 от устаревшего V1-плагина 1.19.3).
- **Приёмка (`docs/drafts/acceptance/phase11/test_u4_*.py`):** packed-бандлы `antigravity` и `claude` блокируют защищённую запись в **чужом** репозитории без локального `./scripts/lcb.py`; `lcb pack --target opencode` и `gemini` больше не помечают сломанные/постфактум хуки как `"probed"`; `validate --strict` отклоняет `a--b` и описания длиной `246` символов.

### `P11.U5` — Расширение скиллов `4 -> 7`, фикс `lcb-state-audit` и честный `run_eval.py` (`D3` + `D10`)

- **Закрывает:** Решение `D3` + `docs/FOLLOWUPS.md:207`, `:235`, `:236`.
- **Зависимости:** `P11.U2`, `P11.U3`, `P11.U4` (чтобы новые скиллы опирались на рабочий `prove-test` и фиксы `triage`/`ground`).
- **May touch:** `skills/lcb-*/SKILL.md` (все 7), `README.md` (`## Skills`), `tests/scenarios/test_scenarios.yaml`, `tests/scenarios/tasks.json`, `tests/unit/test_scenarios_yaml.py`, `tests/scenarios/run_eval.py`.
- **Контракт:**
  1. Развернуть 7 ортогональных `SKILL.md` (по матрице из Раздела 2, каждый `<=45` строк / в лимите слов, `description <= 245` символов с `"Do NOT use for"`), исправив `skills/lcb-state-audit/SKILL.md:26` на `goldfish pack --no-scope`.
  2. В `tests/scenarios/run_eval.py` заменить подстроковый счётчик `lcb_calls` на строгий `shlex`-парсер реального `argv` (отделяющий `--help` и `ls`/`ps`/`grep`) и ужесточить оракул `t1` `cross_package_importers` против ложных совпадений чисел вроде `"2026"` и `"237"`.
  3. Обновить `tests/scenarios/test_scenarios.yaml` и `tests/unit/test_scenarios_yaml.py` под 7 скиллов и провести живой прогон `--discovery` для подтверждения отсутствия коллизий.
- **Приёмка (`docs/drafts/acceptance/phase11/test_u5_*.py`):** `validate --strict --require-skills --builtin-collisions` чист; `--discovery` по всем 7 скиллам (при наличии модельного доступа в прогоне приёмки) даёт `100%` recall, `>=85%` exact single-skill match, `0%` negative FPR; `run_eval.py` не засчитывает `ls lcb.py`, `lcb.py --help` и год `"2026"`.

### `P11.U6` — Мульти-драйверный координатор, детектор стагнации и `readonly_paths` волны

- **Закрывает:** `docs/specs/phase-9.md:213`, `docs/drafts/phase10/phase-10-outline.md:164` и потребность в `readonly_paths` (предотвращение правок тяжёлых посторонних тестов вроде `t3/strong/r2`) и защите от зацикливания.
- **Зависимости:** `P11.U1`, `P11.U4`.
- **May touch:** `scripts/lib/coordinator.py`, `scripts/lib/run.py`, новый плоский модуль `driver_adapters.py (в scripts/lib/)`, `schemas/run.schema.json`, `scripts/lib/guard.py` (`+0` чистых строк или без изменений за счёт `coordinator`/`run`).
- **Контракт:**
  1. Абстракция драйвера в `driver_adapters.py`: унифицированный интерфейс запуска/опроса/отмены воркера в изолированном `git worktree` поверх `OpenCode 2.4 HTTP` (`opencode.py`), `Claude CLI` и `Antigravity CLI` (единый CAS-журнал `refs/worktree/lcb-runs/<id>` и обязательный `host_verify` перед интеграцией).
  2. Детектор отсутствия прогресса в `run.py` / `coordinator.py` (лимит `no_progress_rounds` по повторяющемуся хешу ошибки или пустым диффам), ограничение параллельно открытых веток волн (`max_open_waves`) и поддержка списка `readonly_paths` на волну плана (запрещаемого координатором и при проверке интеграции в `host_verify`).
- **Приёмка (`docs/drafts/acceptance/phase11/test_u6_*.py`):** симуляция сбойного драйвера на моках Claude/Antigravity/OpenCode останавливается детектором стагнации с сохранённым журналом; коммит воркера, затронувший `readonly_paths` плана, отвергается на интеграции.

### `P11.U7` — Плагинные профили `HTTP + SQLite/DB` и `queue worker` (`docs/specs/phase-9.md:214`)

- **Закрывает:** Требование `docs/specs/phase-9.md:214` (переход от одной `cli-json-v1` топологии к трём).
- **Зависимости:** `P11.U3`, `P11.U6`.
- **May touch:** `profiles/http-sqlite-v1/` (новый каталог профиля), `profiles/queue-worker-v1/` (новый каталог профиля), `scripts/lib/project_cli.py`, `scripts/lib/project.py`.
- **Контракт:**
  - **Профиль `profiles/http-sqlite-v1/`:** локальный чистый `bwrap`-обсервер для HTTP-сервиса со встроенной/контейнерной БД — проверка готовности (`/health`), устойчивости миграций и сохранности состояния после перезапуска процесса (без привязки к SaaS Neon).
  - **Профиль `profiles/queue-worker-v1/`:** чистый `bwrap`-обсервер для обработчика очереди — проверка наблюдаемого ack, устойчивости к повторной доставке (idempotency) и отсутствия потери сообщений при краше.
  - Регистрация обоих профилей в `project init/check/accept --spec` с сохранением пиннинга инспектора в `observer-pins.json`.
- **Приёмка (`docs/drafts/acceptance/phase11/test_u7_*.py`):** позитивные прогоны эталонов и отрицательные контроли мутантов (потеря данных после рестарта HTTP-сервиса; дублирование эффекта при повторной доставке сообщения в queue-worker ловятся как fail).

---

## 4. Сознательно вне области Phase 11 (отклонено или отложено в Phase 12+)

- **Отклонено для stdlib-ядра:** стек `--profile regulated-agent` (LinkML, SHACL/SPARQL/Ontop, AWS Cedar/SymCC, RDFox, PROV-O), замена Git-коммиченной `.lcb-policy.json` на мутабельный `.lcb/charter.json`, SaaS-ветвление Neon, JVM/CPG-инструменты (`ArchUnit`, `Joern`), авто-включение `PostToolUse` на дешёвых моделях (`+31.4%` токенов в `tier2_slice`) и генератор `plan-brief` HTML.
- **Отложено в Phase 12+ или внешние профили:** кросс-ОС песочницы (macOS/контейнеры вне Linux `bwrap`), полиглотные графы вызовов для Go/Rust/Java/SQL, 500–5 000-файловый шардированный ревью-кластер, а также доработка `Gemini`/`Codex`/`OpenCode V2` интерактивных адаптеров.

---

## 5. Чеклист готовности к старту Phase 11

1. Выполнить `P11.U0` (owner-коммит + `git tag -f spec-frozen`), убедившись в зелёном прогоне Stop-хука без ручного обхода окружения.
2. По стандартному циклу из `CLAUDE.md` поочерёдно оформить черновики приёмки в `docs/drafts/acceptance/phase11/` (или `docs/drafts/phase-11.md`) и пройти ревью до заморозки `P11.U1..U7`.

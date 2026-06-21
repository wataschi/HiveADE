<script>
  import { onMount } from "svelte";
  import ActivitySidebar from "../qa/ActivitySidebar.svelte";
  import RunDetailView from "../qa/RunDetailView.svelte";
  import { exploreLogLabel } from "../qa/eventFormat.js";
  import { qaActivity } from "../stores/qaActivity.svelte.js";

  let { paneNode = null } = $props();

  let tab = $state("projects");
  let projects = $state([]);
  let cases = $state([]);
  let suites = $state([]);
  let loading = $state(true);
  let error = $state("");
  let selectedProjectId = $state(null);

  let modalOpen = $state(false);
  let modalMode = $state("project");
  let editingId = $state(null);
  let saving = $state(false);

  let formProject = $state({ name: "", base_url_test: "", base_url_prod: "" });
  let formCase = $state({
    title: "",
    description: "",
    priority: "P1",
    preconditions: "",
    expected_result: "",
    stepsText: "[]",
  });
  let formSuite = $state({ name: "", description: "", caseIds: [] });
  let exploreIntent = $state("");
  let exploreId = $state(null);
  let exploreState = $state("");
  let exploreDetail = $state(null);
  let explorePollTimer = null;
  let exploreStartedAt = $state(null);
  let exploreClock = $state(Date.now());
  let generatedCount = $state(0);
  let credModal = $state(false);
  let credUser = $state("");
  let credPass = $state("");

  async function api(path, opts = {}) {
    const res = await fetch(`/api/qa${path}`, {
      headers: { "Content-Type": "application/json" },
      ...opts,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  }

  async function refresh() {
    error = "";
    try {
      const [p, c, s] = await Promise.all([
        api("/projects"),
        api(selectedProjectId ? `/cases?project_id=${selectedProjectId}` : "/cases"),
        api(selectedProjectId ? `/suites?project_id=${selectedProjectId}` : "/suites"),
      ]);
      projects = p.projects ?? [];
      cases = c.cases ?? [];
      suites = s.suites ?? [];
      if (!selectedProjectId && projects.length) {
        selectedProjectId = projects[0].id;
      }
    } catch (e) {
      error = String(e.message || e);
    } finally {
      loading = false;
    }
  }

  onMount(() => {
    refresh();
  });

  $effect(() => {
    if (selectedProjectId) refresh();
  });

  function closeModal() {
    modalOpen = false;
    editingId = null;
  }

  function openProjectModal(project = null) {
    modalMode = "project";
    editingId = project?.id ?? null;
    formProject = project
      ? {
          name: project.name,
          base_url_test: project.base_url_test,
          base_url_prod: project.base_url_prod || "",
        }
      : { name: "", base_url_test: "", base_url_prod: "" };
    modalOpen = true;
  }

  function openCaseModal(testCase = null) {
    modalMode = "case";
    editingId = testCase?.id ?? null;
    formCase = testCase
      ? {
          title: testCase.title,
          description: testCase.description || "",
          priority: testCase.priority || "P1",
          preconditions: testCase.preconditions || "",
          expected_result: testCase.expected_result || "",
          stepsText: JSON.stringify(testCase.steps || [], null, 2),
        }
      : {
          title: "",
          description: "",
          priority: "P1",
          preconditions: "",
          expected_result: "",
          stepsText: "[]",
        };
    modalOpen = true;
  }

  function openSuiteModal(suite = null) {
    modalMode = "suite";
    editingId = suite?.id ?? null;
    formSuite = suite
      ? {
          name: suite.name,
          description: suite.description || "",
          caseIds: (suite.items || []).map((i) => i.case_id),
        }
      : { name: "", description: "", caseIds: cases.map((c) => c.id) };
    modalOpen = true;
  }

  function toggleSuiteCase(caseId) {
    if (formSuite.caseIds.includes(caseId)) {
      formSuite.caseIds = formSuite.caseIds.filter((id) => id !== caseId);
    } else {
      formSuite.caseIds = [...formSuite.caseIds, caseId];
    }
  }

  async function saveProject() {
    saving = true;
    try {
      if (editingId) {
        await api(`/projects/${editingId}`, {
          method: "PATCH",
          body: JSON.stringify(formProject),
        });
      } else {
        await api("/projects", {
          method: "POST",
          body: JSON.stringify(formProject),
        });
      }
      closeModal();
      await refresh();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function deleteProject(project) {
    if (!confirm(`Видалити проєкт «${project.name}»?`)) return;
    try {
      await api(`/projects/${project.id}`, { method: "DELETE" });
      if (selectedProjectId === project.id) selectedProjectId = null;
      await refresh();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  async function saveCase() {
    if (!selectedProjectId && !editingId) return;
    saving = true;
    try {
      let steps = [];
      try {
        steps = JSON.parse(formCase.stepsText || "[]");
      } catch {
        throw new Error("Invalid steps JSON");
      }
      const body = {
        title: formCase.title,
        description: formCase.description,
        priority: formCase.priority,
        preconditions: formCase.preconditions,
        expected_result: formCase.expected_result,
        steps,
      };
      if (editingId) {
        await api(`/cases/${editingId}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        });
      } else {
        await api("/cases", {
          method: "POST",
          body: JSON.stringify({ ...body, project_id: selectedProjectId }),
        });
      }
      closeModal();
      await refresh();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function deleteCase(testCase) {
    if (!confirm(`Видалити кейс «${testCase.title}»?`)) return;
    try {
      await api(`/cases/${testCase.id}`, { method: "DELETE" });
      await refresh();
    } catch (e) {
      error = String(e.message || e);
    }
  }

  function exploreStorageKey(projectId) {
    return `hiveade.qa.explore.${projectId}`;
  }

  function exploreBusy(state = exploreState) {
    return state === "exploring" || state === "pending";
  }

  let exploreElapsedSec = $derived(
    exploreStartedAt && exploreBusy()
      ? Math.max(0, Math.floor((exploreClock - exploreStartedAt) / 1000))
      : 0,
  );

  let explorePhase = $derived.by(() => {
    const log = exploreDetail?.exploration_log;
    if (log?.length) {
      const last = log[log.length - 1];
      return exploreLogLabel(last);
    }
    if (exploreState === "pending") return "Очікування worker…";
    if (exploreBusy()) return "Запуск explore…";
    return "";
  });

  $effect(() => {
    if (!exploreBusy() || !exploreStartedAt) return;
    exploreClock = Date.now();
    const id = setInterval(() => {
      exploreClock = Date.now();
    }, 1000);
    return () => clearInterval(id);
  });

  function persistExploreSession() {
    if (!selectedProjectId || !exploreId) return;
    sessionStorage.setItem(
      exploreStorageKey(selectedProjectId),
      JSON.stringify({
        exploreId,
        intent: exploreIntent,
        startedAt: exploreStartedAt,
      }),
    );
  }

  function clearExploreSession() {
    if (selectedProjectId) {
      sessionStorage.removeItem(exploreStorageKey(selectedProjectId));
    }
  }

  function explorationStartTime(exp, storedStartedAt = null) {
    if (storedStartedAt) return storedStartedAt;
    if (exp?.created_at) return new Date(exp.created_at).getTime();
    return Date.now();
  }

  function mergeExploreStreamEvent(data) {
    if (data.exploration) {
      exploreState = data.exploration.state;
      exploreDetail = data.exploration;
      return;
    }
    if (data.type === "exploration_failed") {
      exploreState = "failed";
      exploreDetail = {
        ...(exploreDetail || {}),
        error_message: data.error || data.summary || exploreDetail?.error_message,
      };
      return;
    }
    if (data.type === "exploration_done") {
      exploreState = "completed";
      return;
    }
    if (!exploreDetail) exploreDetail = {};
    if (data.type === "exploration_action" && data.detail) {
      const log = [...(exploreDetail.exploration_log || [])];
      const last = log[log.length - 1];
      const same =
        last &&
        last.action === data.detail.action &&
        JSON.stringify(last) === JSON.stringify(data.detail);
      if (!same) log.push(data.detail);
      exploreDetail = { ...exploreDetail, exploration_log: log };
    }
    if (data.type === "element_found") {
      const elements = [...(exploreDetail.elements || [])];
      if (data.element && !elements.some((e) => e.ref === data.element)) {
        elements.push({ ref: data.element, label: data.label, verified: true });
      }
      exploreDetail = { ...exploreDetail, elements };
    }
    if (data.type === "page_loaded" && data.url) {
      const pages = [...(exploreDetail.pages_visited || [])];
      if (!pages.some((p) => p.url === data.url)) {
        pages.push({ url: data.url });
      }
      exploreDetail = { ...exploreDetail, pages_visited: pages };
    }
  }

  async function applyExploration(exp, { restoreIntent = false } = {}) {
    if (!exp) return;
    exploreId = exp.id;
    exploreState = exp.state;
    exploreDetail = exp;
    if (restoreIntent && exp.intent && !exploreIntent.trim()) {
      exploreIntent = exp.intent;
    }
    persistExploreSession();
    if (exploreBusy(exp.state)) {
      if (!exploreStartedAt) {
        exploreStartedAt = explorationStartTime(exp);
      }
      startExplorePoll(exp.id);
    } else {
      stopExplorePoll();
      exploreStartedAt = null;
    }
  }

  async function restoreLatestExplore() {
    if (!selectedProjectId || tab !== "explore") return;
    if (exploreId && exploreBusy()) return;
    try {
      const stored = sessionStorage.getItem(exploreStorageKey(selectedProjectId));
      if (stored) {
        const { exploreId: sid, startedAt } = JSON.parse(stored);
        if (sid) {
          const exp = await api(`/explorations/${sid}`);
          if (exp?.project_id === selectedProjectId) {
            if (startedAt) exploreStartedAt = startedAt;
            await applyExploration(exp, { restoreIntent: true });
            return;
          }
        }
      }
      const active = await api(
        `/explorations?project_id=${encodeURIComponent(selectedProjectId)}&limit=1&active_only=true`,
      );
      if (active?.[0]) {
        await applyExploration(active[0], { restoreIntent: true });
        return;
      }
      const recent = await api(
        `/explorations?project_id=${encodeURIComponent(selectedProjectId)}&limit=1`,
      );
      if (recent?.[0] && ["completed", "failed", "needs_credentials"].includes(recent[0].state)) {
        await applyExploration(recent[0], { restoreIntent: true });
      }
    } catch {
      /* ignore restore errors */
    }
  }

  function exploreStateLabel(state) {
    const labels = {
      pending: "Запуск AI explore…",
      exploring: "AI досліджує сайт у браузері…",
      needs_credentials: "Потрібен логін",
      completed: "Дослідження завершено",
      failed: "Помилка дослідження",
    };
    return labels[state] || state || "—";
  }

  function stopExplorePoll() {
    if (explorePollTimer) {
      clearInterval(explorePollTimer);
      explorePollTimer = null;
    }
  }

  $effect(() => {
    if (tab === "explore" && selectedProjectId) {
      restoreLatestExplore();
    }
    return () => {
      stopExplorePoll();
    };
  });

  async function refreshExploration(id = exploreId) {
    if (!id) return null;
    const exp = await api(`/explorations/${id}`);
    exploreState = exp.state;
    exploreDetail = exp;
    if (exp.state === "needs_credentials") credModal = true;
    if (["completed", "failed", "needs_credentials"].includes(exp.state)) {
      stopExplorePoll();
      if (exp.state === "failed" || exp.state === "completed") {
        exploreStartedAt = null;
      }
    }
    return exp;
  }

  function startExplorePoll(id) {
    stopExplorePoll();
    explorePollTimer = setInterval(() => {
      refreshExploration(id).catch(() => {});
    }, 2000);
  }

  async function startExplore() {
    if (!selectedProjectId || !exploreIntent.trim()) return;
    saving = true;
    error = "";
    generatedCount = 0;
    exploreDetail = null;
    exploreState = "exploring";
    exploreStartedAt = Date.now();
    try {
      const exp = await api("/explorations", {
        method: "POST",
        body: JSON.stringify({
          project_id: selectedProjectId,
          intent: exploreIntent.trim(),
          environment: "test",
        }),
      });
      await applyExploration(exp);
      startExplorePoll(exp.id);
      const es = new EventSource(`/api/qa/explorations/${exp.id}/stream`);
      es.onmessage = (ev) => {
        const data = JSON.parse(ev.data);
        mergeExploreStreamEvent(data);
        if (data.exploration?.state === "needs_credentials") {
          credModal = true;
          es.close();
          stopExplorePoll();
        }
        if (data.type === "exploration_done" || data.type === "snapshot") {
          if (data.exploration) mergeExploreStreamEvent(data);
        }
        if (data.type === "exploration_done" || data.type === "exploration_failed") {
          mergeExploreStreamEvent(data);
          stopExplorePoll();
          exploreStartedAt = null;
          refreshExploration(exploreId).catch(() => {});
          es.close();
        }
      };
      es.onerror = () => {
        stopExplorePoll();
      };
      await refreshExploration(exp.id);
    } catch (e) {
      error = String(e.message || e);
      exploreState = "";
      exploreStartedAt = null;
    } finally {
      saving = false;
    }
  }

  async function submitCreds() {
    if (!exploreId) return;
    await api(`/explorations/${exploreId}/credentials`, {
      method: "POST",
      body: JSON.stringify({
        username: credUser,
        password: credPass,
        save_profile: false,
      }),
    });
    credModal = false;
    exploreState = "exploring";
    startExplorePoll(exploreId);
    await refreshExploration(exploreId);
  }

  async function generateFromExplore() {
    if (!exploreId || exploreState !== "completed") return;
    saving = true;
    try {
      const res = await api("/generate", {
        method: "POST",
        body: JSON.stringify({ exploration_id: exploreId, intent: exploreIntent }),
      });
      generatedCount = (res.cases ?? []).length;
      exploreId = null;
      exploreState = "";
      exploreDetail = null;
      exploreStartedAt = null;
      clearExploreSession();
      tab = "cases";
      await refresh();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function runCase(caseId) {
    if (!selectedProjectId) return;
    try {
      await api("/runs", {
        method: "POST",
        body: JSON.stringify({
          project_id: selectedProjectId,
          case_id: caseId,
          environment: "test",
        }),
      });
    } catch (e) {
      error = String(e.message || e);
    }
  }

  async function runSuite(suiteId) {
    if (!selectedProjectId) return;
    try {
      await api("/runs", {
        method: "POST",
        body: JSON.stringify({
          project_id: selectedProjectId,
          suite_id: suiteId,
          environment: "test",
        }),
      });
    } catch (e) {
      error = String(e.message || e);
    }
  }

  async function saveSuite() {
    if (!selectedProjectId && !editingId) return;
    saving = true;
    try {
      const items = formSuite.caseIds.map((id, i) => ({
        case_id: id,
        order_index: i,
        stop_on_failure: true,
      }));
      if (editingId) {
        await api(`/suites/${editingId}`, {
          method: "PATCH",
          body: JSON.stringify({
            name: formSuite.name,
            description: formSuite.description,
          }),
        });
        await api(`/suites/${editingId}/items`, {
          method: "PUT",
          body: JSON.stringify({ items }),
        });
      } else {
        await api("/suites", {
          method: "POST",
          body: JSON.stringify({
            project_id: selectedProjectId,
            name: formSuite.name,
            description: formSuite.description,
            items,
          }),
        });
      }
      closeModal();
      await refresh();
    } catch (e) {
      error = String(e.message || e);
    } finally {
      saving = false;
    }
  }

  async function deleteSuite(suite) {
    if (!confirm(`Видалити suite «${suite.name}»?`)) return;
    try {
      await api(`/suites/${suite.id}`, { method: "DELETE" });
      await refresh();
    } catch (e) {
      error = String(e.message || e);
    }
  }
</script>

<div class="qa-root">
  <nav class="qa-nav">
    <button type="button" class:active={tab === "projects"} onclick={() => (tab = "projects")}>Projects</button>
    <button type="button" class:active={tab === "cases"} onclick={() => (tab = "cases")}>Cases</button>
    <button type="button" class:active={tab === "suites"} onclick={() => (tab = "suites")}>Suites</button>
    <button type="button" class:active={tab === "explore"} onclick={() => (tab = "explore")}>Explore</button>
    <div class="nav-spacer"></div>
    <select bind:value={selectedProjectId} class="proj-select" aria-label="QA проєкт">
      <option value={null}>Усі проєкти</option>
      {#each projects as p (p.id)}
        <option value={p.id}>{p.name}</option>
      {/each}
    </select>
  </nav>

  <div class="qa-body">
    <div class="qa-center">
          {#if error}
            <div class="banner err">{error}</div>
          {/if}
          {#if loading}
            <p class="muted">Завантаження…</p>
          {:else if tab === "detail"}
            <RunDetailView runItemId={qaActivity.selectedRunItemId} />
          {:else if tab === "projects"}
            <div class="toolbar">
              <button type="button" onclick={() => openProjectModal()}>+ Project</button>
            </div>
            <ul class="list">
              {#each projects as p (p.id)}
                <li class="card">
                  <div class="card-head">
                    <strong>{p.name}</strong>
                    <div class="actions">
                      <button type="button" class="link" onclick={() => (selectedProjectId = p.id)}>Select</button>
                      <button type="button" class="link" onclick={() => openProjectModal(p)}>Edit</button>
                      <button type="button" class="link danger" onclick={() => deleteProject(p)}>Delete</button>
                    </div>
                  </div>
                  <div class="sub">test: {p.base_url_test}</div>
                  {#if p.base_url_prod}
                    <div class="sub">prod: {p.base_url_prod}</div>
                  {/if}
                </li>
              {:else}
                <li class="muted">Немає проєктів</li>
              {/each}
            </ul>
          {:else if tab === "cases"}
            <div class="toolbar">
              <button type="button" onclick={() => openCaseModal()} disabled={!selectedProjectId}>+ Case</button>
            </div>
            <table class="tbl">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>P</th>
                  <th>Status</th>
                  <th>Ground</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {#each cases as c (c.id)}
                  <tr>
                    <td>{c.title}</td>
                    <td>{c.priority}</td>
                    <td>{c.status}</td>
                    <td>{Math.round((c.grounding_score || 0) * 100)}%</td>
                    <td class="actions">
                      <button type="button" class="link" onclick={() => runCase(c.id)}>Run</button>
                      <button type="button" class="link" onclick={() => openCaseModal(c)}>Edit</button>
                      <button type="button" class="link danger" onclick={() => deleteCase(c)}>Delete</button>
                    </td>
                  </tr>
                {:else}
                  <tr>
                    <td colspan="5" class="muted">Немає кейсів</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          {:else if tab === "suites"}
            <div class="toolbar">
              <button
                type="button"
                onclick={() => openSuiteModal()}
                disabled={!selectedProjectId}
              >
                + Suite
              </button>
            </div>
            <ul class="list">
              {#each suites as s (s.id)}
                <li class="card">
                  <div class="card-head">
                    <strong>{s.name}</strong>
                    <div class="actions">
                      <button type="button" class="link" onclick={() => runSuite(s.id)}>Run suite</button>
                      <button type="button" class="link" onclick={() => openSuiteModal(s)}>Edit</button>
                      <button type="button" class="link danger" onclick={() => deleteSuite(s)}>Delete</button>
                    </div>
                  </div>
                  <div class="sub">{s.items?.length || 0} cases · {s.strategy}</div>
                  {#if s.description}
                    <div class="sub">{s.description}</div>
                  {/if}
                </li>
              {:else}
                <li class="muted">Немає suites</li>
              {/each}
            </ul>
          {:else if tab === "explore"}
            <div class="explore">
              <h3>Крок 1–2: Дослідити сайт → згенерувати кейси</h3>
              <p class="explore-hint">
                Explore <strong>не запускає тест</strong> — AI заходить на ваш test URL, знаходить кнопки/поля,
                потім створює тест-кейси у вкладці <strong>Cases</strong>. Запуск тестів — окремо (Run).
              </p>

              <ol class="explore-steps">
                <li class:done={exploreIntent.trim()}>Опишіть сценарій (intent)</li>
                <li class:done={exploreState === "completed"} class:active={exploreBusy()}>
                  Start explore — AI відкриває сайт
                </li>
                <li class:done={generatedCount > 0} class:active={exploreState === "completed"}>
                  Generate cases — кейси потрапляють у Cases
                </li>
                <li>Cases → Run або Suites → Run suite</li>
              </ol>

              <label class="explore-label" for="qa-explore-intent">Intent (що перевірити)</label>
              <textarea
                id="qa-explore-intent"
                bind:value={exploreIntent}
                placeholder="Напр.: відкрити головну → розділ Набори даних → перевірити картку наявність полів…"
                rows="4"
              ></textarea>

              <div class="explore-actions">
                <button
                  type="button"
                  class="primary"
                  onclick={startExplore}
                  disabled={!selectedProjectId || !exploreIntent.trim() || saving || exploreBusy()}
                >
                  {exploreBusy() ? "Дослідження…" : "Start explore"}
                </button>
                {#if exploreState === "completed"}
                  <button type="button" class="primary" onclick={generateFromExplore} disabled={saving}>
                    Generate cases →
                  </button>
                {/if}
              </div>

              {#if !exploreId && !exploreBusy()}
                <div class="explore-idle">
                  <strong>Зараз explore не запущено.</strong>
                  <p>Заповніть intent і натисніть <strong>Start explore</strong>. Під час роботи тут зʼявиться live-log дій AI.</p>
                  <p class="sub">У sidebar «Explore завершено» — це <em>минулі</em> дослідження, не поточний процес.</p>
                </div>
              {/if}

              {#if exploreId}
                <div class="explore-status state-{exploreState}">
                  <div class="status-head">
                    <strong>{exploreStateLabel(exploreState)}</strong>
                    {#if exploreBusy()}
                      <span class="spinner" aria-hidden="true"></span>
                      <span class="elapsed">{exploreElapsedSec}s</span>
                    {/if}
                  </div>
                  {#if exploreBusy()}
                    <p class="live-hint">
                      {#if explorePhase}
                        <strong>{explorePhase}</strong>
                      {:else}
                        AI викликає browser tools (navigate, click, discover…). Це може зайняти 1–3 хв.
                      {/if}
                    </p>
                  {/if}
                  {#if exploreDetail?.elements?.length}
                    <div class="sub">Знайдено елементів: {exploreDetail.elements.length}</div>
                  {/if}
                  {#if exploreDetail?.pages_visited?.length}
                    <div class="sub">Сторінок відвідано: {exploreDetail.pages_visited.length}</div>
                  {/if}
                  {#if exploreDetail?.exploration_log?.length}
                    <ul class="explore-log">
                      {#each exploreDetail.exploration_log.slice(-20) as entry, i (i)}
                        <li>
                          <span class="log-action">{exploreLogLabel(entry)}</span>
                        </li>
                      {/each}
                    </ul>
                  {/if}
                  {#if exploreState === "failed" && exploreDetail?.error_message}
                    <pre class="err-box">{exploreDetail.error_message}</pre>
                  {/if}
                  {#if exploreState === "completed"}
                    <p class="next-hint">
                      Натисніть <strong>Generate cases →</strong>, потім перейдіть у <button type="button" class="link" onclick={() => (tab = "cases")}>Cases</button>
                      і перевірте згенеровані кроки.
                    </p>
                  {/if}
                </div>
              {/if}

              {#if !selectedProjectId}
                <p class="warn">Оберіть проєкт у списку зверху справа (не «All projects»).</p>
              {/if}

              {#if generatedCount > 0}
                <p class="success">Створено {generatedCount} кейс(ів) — див. вкладку Cases.</p>
              {/if}
            </div>
          {/if}
    </div>
    <ActivitySidebar
      projectId={selectedProjectId}
      onSelectRunItem={() => {
        tab = "detail";
      }}
    />
  </div>
</div>

{#if modalOpen}
  <div class="modal-back" role="presentation" onclick={closeModal}>
    <div class="modal" role="dialog" onclick={(e) => e.stopPropagation()}>
      {#if modalMode === "project"}
        <h3>{editingId ? "Edit project" : "New project"}</h3>
        <label>Name<input bind:value={formProject.name} /></label>
        <label>Test URL<input bind:value={formProject.base_url_test} placeholder="https://test.example.com" /></label>
        <label>Prod URL<input bind:value={formProject.base_url_prod} placeholder="https://example.com" /></label>
        <button type="button" onclick={saveProject} disabled={saving}>Save</button>
      {:else if modalMode === "case"}
        <h3>{editingId ? "Edit case" : "New case"}</h3>
        <label>Title<input bind:value={formCase.title} /></label>
        <label>Description<textarea bind:value={formCase.description} rows="2"></textarea></label>
        <label>Priority<select bind:value={formCase.priority}><option>P0</option><option>P1</option><option>P2</option><option>P3</option></select></label>
        <label>Preconditions<textarea bind:value={formCase.preconditions} rows="2"></textarea></label>
        <label>Expected result<textarea bind:value={formCase.expected_result} rows="2"></textarea></label>
        <label>Steps JSON<textarea bind:value={formCase.stepsText} rows="6"></textarea></label>
        <button type="button" onclick={saveCase} disabled={saving}>Save</button>
      {:else if modalMode === "suite"}
        <h3>{editingId ? "Edit suite" : "New suite"}</h3>
        <label>Name<input bind:value={formSuite.name} /></label>
        <label>Description<textarea bind:value={formSuite.description} rows="2"></textarea></label>
        <div class="suite-cases">
          <span class="suite-cases-label">Cases ({formSuite.caseIds.length} selected)</span>
          {#if cases.length}
            <ul class="case-checklist">
              {#each cases as c (c.id)}
                <li>
                  <label class="case-check">
                    <input
                      type="checkbox"
                      checked={formSuite.caseIds.includes(c.id)}
                      onchange={() => toggleSuiteCase(c.id)}
                    />
                    <span>{c.title}</span>
                    <span class="sub">{c.priority}</span>
                  </label>
                </li>
              {/each}
            </ul>
          {:else}
            <p class="muted">Немає кейсів у проєкті</p>
          {/if}
        </div>
        <button type="button" onclick={saveSuite} disabled={saving || !formSuite.name.trim()}>Save</button>
      {/if}
      <button type="button" class="cancel" onclick={closeModal}>Cancel</button>
    </div>
  </div>
{/if}

{#if credModal}
  <div class="modal-back" role="presentation">
    <div class="modal" role="dialog">
      <h3>Credentials required</h3>
      <label>Username<input bind:value={credUser} /></label>
      <label>Password<input type="password" bind:value={credPass} /></label>
      <button type="button" onclick={submitCreds}>Continue</button>
    </div>
  </div>
{/if}

<style>
  .qa-root {
    display: flex;
    flex-direction: column;
    height: 100%;
    min-height: 0;
    background: var(--bg-panel);
    color: var(--text);
  }

  .qa-nav {
    display: flex;
    gap: 4px;
    padding: 6px 8px;
    border-bottom: 1px solid var(--border);
    align-items: center;
    background: var(--bg-elevated);
  }

  .qa-nav button {
    background: transparent;
    border: none;
    color: var(--text-muted);
    padding: 6px 10px;
    border-radius: 4px;
    cursor: pointer;
    font-size: 12px;
  }

  .qa-nav button.active {
    background: var(--bg-deep);
    color: var(--accent);
  }

  .nav-spacer {
    flex: 1;
  }

  .proj-select {
    font-size: 0.68rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--accent);
    background: var(--bg-deep);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 4px 8px;
    max-width: 180px;
    cursor: pointer;
  }

  .proj-select:focus {
    outline: 1px solid var(--accent-dim);
  }

  .proj-select option {
    background: var(--bg-elevated);
    color: var(--text);
    text-transform: none;
    font-weight: 400;
  }

  .qa-body {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: row;
  }

  .qa-center {
    flex: 1;
    min-width: 0;
    height: 100%;
    overflow-y: auto;
    padding: 12px;
  }

  .qa-body :global(aside.sidebar) {
    width: 320px;
    flex-shrink: 0;
  }

  .toolbar {
    margin-bottom: 10px;
  }

  .toolbar button,
  .explore button {
    background: var(--accent, #3b82f6);
    color: #fff;
    border: none;
    padding: 6px 12px;
    border-radius: 4px;
    cursor: pointer;
    font-size: 12px;
  }

  .list {
    list-style: none;
    padding: 0;
    margin: 0;
  }

  .card {
    padding: 10px;
    border: 1px solid var(--border, #333);
    border-radius: 6px;
    margin-bottom: 8px;
  }

  .card-head {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 8px;
    margin-bottom: 4px;
  }

  .actions {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    justify-content: flex-end;
  }

  .tbl .actions {
    white-space: nowrap;
  }

  .link.danger {
    color: var(--danger, #f87171);
  }

  .sub {
    font-size: 11px;
    opacity: 0.7;
  }

  .link {
    background: none;
    border: none;
    color: var(--accent, #60a5fa);
    cursor: pointer;
    font-size: 11px;
    padding: 0;
  }

  .tbl {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
  }

  .tbl th,
  .tbl td {
    border-bottom: 1px solid var(--border, #333);
    padding: 6px 8px;
    text-align: left;
  }

  .banner.err {
    background: #450a0a;
    padding: 8px;
    border-radius: 4px;
    margin-bottom: 8px;
    font-size: 12px;
  }

  .muted {
    opacity: 0.6;
    font-size: 12px;
  }

  .explore textarea {
    width: 100%;
    margin: 8px 0 12px;
    background: var(--bg-deep);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 10px;
    font-size: 13px;
    line-height: 1.45;
  }

  .explore-hint {
    font-size: 12px;
    color: var(--text-muted);
    margin: 0 0 12px;
    line-height: 1.5;
  }

  .explore-steps {
    margin: 0 0 16px;
    padding-left: 20px;
    font-size: 12px;
    color: var(--text-muted);
  }

  .explore-steps li {
    margin-bottom: 4px;
  }

  .explore-steps li.active {
    color: var(--accent);
    font-weight: 600;
  }

  .explore-steps li.done {
    color: var(--text);
  }

  .explore-label {
    display: block;
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--text-muted);
    margin-bottom: 4px;
  }

  .explore-actions {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 12px;
  }

  .explore-status {
    padding: 12px;
    border-radius: var(--radius);
    border: 1px solid var(--border);
    background: var(--bg-elevated);
    font-size: 13px;
  }

  .explore-status.state-completed {
    border-color: var(--accent-dim);
  }

  .explore-status.state-failed {
    border-color: var(--danger);
  }

  .explore-status.state-exploring,
  .explore-status.state-pending {
    border-color: var(--warning);
    animation: explore-pulse 2s ease-in-out infinite;
  }

  @keyframes explore-pulse {
    0%,
    100% {
      box-shadow: 0 0 0 0 transparent;
    }
    50% {
      box-shadow: 0 0 0 2px color-mix(in srgb, var(--warning) 35%, transparent);
    }
  }

  .explore-idle {
    padding: 12px;
    margin-bottom: 12px;
    border-radius: var(--radius);
    border: 1px dashed var(--border);
    background: var(--bg-elevated);
    font-size: 13px;
  }

  .explore-idle p {
    margin: 6px 0 0;
    color: var(--text-muted);
    font-size: 12px;
  }

  .status-head {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .elapsed {
    font-size: 12px;
    color: var(--warning);
    font-variant-numeric: tabular-nums;
  }

  .live-hint {
    margin: 8px 0 0;
    font-size: 12px;
    color: var(--text-muted);
  }

  .explore-log {
    list-style: none;
    margin: 10px 0 0;
    padding: 0;
    max-height: 160px;
    overflow-y: auto;
    border-top: 1px solid var(--border);
    padding-top: 8px;
  }

  .explore-log li {
    display: flex;
    gap: 8px;
    font-size: 11px;
    padding: 3px 0;
    border-bottom: 1px solid color-mix(in srgb, var(--border) 50%, transparent);
  }

  .log-action {
    flex-shrink: 0;
    color: var(--accent);
    min-width: 100px;
  }

  .log-detail {
    color: var(--text-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .spinner {
    display: inline-block;
    width: 12px;
    height: 12px;
    margin-left: 8px;
    border: 2px solid var(--border);
    border-top-color: var(--accent);
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
    vertical-align: middle;
  }

  @keyframes spin {
    to {
      transform: rotate(360deg);
    }
  }

  .next-hint {
    margin: 10px 0 0;
    font-size: 12px;
    color: var(--text-muted);
  }

  .warn {
    color: var(--warning);
    font-size: 12px;
  }

  .success {
    color: var(--accent);
    font-size: 13px;
    margin-top: 12px;
  }

  .err-box {
    margin-top: 8px;
    padding: 8px;
    background: #450a0a;
    border-radius: 4px;
    font-size: 11px;
    overflow-x: auto;
  }

  .explore button.primary {
    background: #064e3b;
    border-color: var(--accent-dim);
    color: var(--accent);
  }

  .modal-back {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.6);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 100;
  }

  .modal {
    background: var(--surface-2, #1a1a1e);
    padding: 16px;
    border-radius: 8px;
    min-width: 320px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .modal label {
    display: flex;
    flex-direction: column;
    gap: 4px;
    font-size: 12px;
  }

  .modal input,
  .modal textarea,
  .modal select {
    background: var(--surface-1, #111);
    color: inherit;
    border: 1px solid var(--border, #444);
    border-radius: 4px;
    padding: 6px 8px;
  }

  .modal .cancel {
    background: transparent;
    border: 1px solid var(--border, #444);
    color: inherit;
    padding: 6px;
    cursor: pointer;
  }

  .suite-cases {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .suite-cases-label {
    font-size: 12px;
    color: var(--text-muted);
  }

  .case-checklist {
    list-style: none;
    margin: 0;
    padding: 0;
    max-height: 160px;
    overflow-y: auto;
    border: 1px solid var(--border, #444);
    border-radius: 4px;
  }

  .case-checklist li {
    border-bottom: 1px solid var(--border, #333);
  }

  .case-checklist li:last-child {
    border-bottom: none;
  }

  .case-check {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 8px;
    font-size: 12px;
    cursor: pointer;
  }

  .case-check input {
    flex-shrink: 0;
  }

  .case-check .sub {
    margin-left: auto;
  }
</style>

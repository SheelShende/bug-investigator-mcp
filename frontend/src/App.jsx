import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import TrisectLogo from "./components/TrisectLogo";
import remarkGfm from "remark-gfm";
import {
  Bug,
  Send,
  Square,
  RotateCcw,
  Copy,
  Check,
  Download,
  AlertTriangle,
  Loader2,
  Command,
  FileText,
  RefreshCw,
  PanelLeftClose,
  PanelLeftOpen,
  FolderGit2,
  Terminal,
  GitBranch,
  Database,
  ArrowRight,
  Layers,
  Plus,
  Trash2,
  LogIn,
  LogOut,
  Lock,
} from "lucide-react";
import McpTopology from "./components/McpTopology";
import TracePanel from "./components/TracePanel";
import ReportModal from "./components/ReportModal";
import CommandPalette from "./components/CommandPalette";
import ConnectProjectModal from "./components/ConnectProjectModal";
import AuthModal from "./components/AuthModal";
import { supabase } from "./lib/supabase";
import {
  clearSession,
  deleteProject,
  fetchProjectStatus,
  fetchProjects,
  fetchReportContent,
  fetchReports,
  streamInvestigation,
} from "./lib/api";

const INCIDENT_SCENARIOS = {
  "demo-shop": [
    {
      id: "checkout-500",
      severity: "P0 INCIDENT",
      sevClass: "sev-p0",
      title: "Checkout 500 Crash Triage",
      summary:
        "Correlate prod.log exceptions with the breaking commit diff, verify the SQLite schema, and export a post-mortem.",
      servers: ["logs", "github", "db"],
      prompt:
        "Users are hitting 500 errors on checkout. Investigate the logs, find the offending commit, verify the DB schema, check which affected users exist in the database, and export a Markdown post-mortem named checkout_500_postmortem.",
    },
    {
      id: "impact-audit",
      severity: "BLAST RADIUS",
      sevClass: "sev-warn",
      title: "Affected Customer Lookup",
      summary:
        "Extract failing user IDs from error logs and run a read-only SQL join to identify impacted accounts.",
      servers: ["logs", "db"],
      prompt:
        "Summarize the log error counts and run a read-only query to list the names, emails, and plans of all users impacted by the recent errors.",
    },
    {
      id: "commit-drift",
      severity: "SCHEMA DRIFT",
      sevClass: "sev-info",
      title: "Recent Commits vs. Live Schema",
      summary:
        "Inspect the latest commits and cross-check every referenced column against the live database tables.",
      servers: ["github", "db"],
      prompt:
        "Inspect the latest 3 commits and their diffs, then verify whether all columns referenced in the code exist in the current database schema.",
    },
  ],
  default: [
    {
      id: "live-health",
      severity: "LIVE AUDIT",
      sevClass: "sev-p0",
      title: "72h Production Incident Sweep",
      summary:
        "Scan live cloud logs for errors or 5xx responses, cross-check recent commits, and verify Postgres tables.",
      servers: ["logs", "github", "db"],
      prompt:
        "Check the logs from the last 72 hours for any errors, exceptions, or warnings, inspect the latest 3 commits in the repository, and verify the live database tables and columns.",
    },
    {
      id: "schema-check",
      severity: "SCHEMA DRIFT",
      sevClass: "sev-info",
      title: "Repository vs. Database Schema Audit",
      summary: "Compare recent backend code changes against the active production schema.",
      servers: ["github", "db"],
      prompt:
        "List all tables in the active database, describe their columns, and inspect recent GitHub commits to verify whether backend models match the live schema.",
    },
    {
      id: "log-search",
      severity: "LOG TELEMETRY",
      sevClass: "sev-warn",
      title: "5xx & Exception Pattern Scan",
      summary: "Query recent log volumes, error counts, and pinpoint recurring runtime exceptions.",
      servers: ["logs"],
      prompt:
        "Fetch log statistics and search the last 72 hours of logs for any 500 errors, timeouts, or exceptions, and summarize your findings.",
    },
  ],
};

function triggerDownload(filename, content) {
  const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename.endsWith(".md") ? filename : `${filename}.md`;
  a.click();
  URL.revokeObjectURL(url);
}

export default function App() {
  const [authSession, setAuthSession] = useState(null);
  const [authReady, setAuthReady] = useState(!supabase);
  const [authOpen, setAuthOpen] = useState(false);

  const [projects, setProjects] = useState([]);
  const [activeProject, setActiveProject] = useState("");
  const [projectStatus, setProjectStatus] = useState(null);
  const [bootingProject, setBootingProject] = useState(false);
  const [bootError, setBootError] = useState("");
  const [vaultError, setVaultError] = useState("");

  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [connectOpen, setConnectOpen] = useState(false);
  const [mutationsAllowed, setMutationsAllowed] = useState(false);
  const [publicMode, setPublicMode] = useState(false);
  const [cloudVaultEnabled, setCloudVaultEnabled] = useState(false);

  const [sessionId, setSessionId] = useState("");
  const [messages, setMessages] = useState([]);
  const [traces, setTraces] = useState([]);
  const [prompt, setPrompt] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [liveStatus, setLiveStatus] = useState("");
  const [activeServer, setActiveServer] = useState("");
  const [activeTool, setActiveTool] = useState("");
  const [copiedId, setCopiedId] = useState(null);

  const [reports, setReports] = useState([]);
  const [loadingReports, setLoadingReports] = useState(false);
  const [modalReport, setModalReport] = useState({ filename: "", content: "" });

  const abortRef = useRef(null);
  const chatEndRef = useRef(null);
  const activeProjectRef = useRef("");
  const lastHydratedRef = useRef("");

  const authUserId = authSession?.user?.id || "";
  const isSignedIn = Boolean(authSession?.user);
  const userEmail = authSession?.user?.email || "";
  const cloudVaultMode = publicMode && cloudVaultEnabled && isSignedIn;

  useEffect(() => {
    activeProjectRef.current = activeProject;
  }, [activeProject]);

  useEffect(() => {
    if (!supabase) return;
    let mounted = true;

    supabase.auth.getSession().then(({ data }) => {
      if (!mounted) return;
      setAuthSession(data?.session || null);
      setAuthReady(true);
    });

    const { data: listener } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      if (!mounted) return;
      setAuthSession(nextSession || null);
      setAuthReady(true);
    });

    return () => {
      mounted = false;
      listener?.subscription?.unsubscribe();
    };
  }, []);

  const loadReports = useCallback(async () => {
    setLoadingReports(true);
    try {
      const data = await fetchReports();
      setReports(data.reports || []);
    } catch {
      // ignore if backend not reachable yet
    } finally {
      setLoadingReports(false);
    }
  }, []);

  const hydrateProject = useCallback(async (projectName) => {
    if (!projectName) return;
    lastHydratedRef.current = projectName;
    setBootingProject(true);
    setBootError("");
    setProjectStatus(null);
    try {
      const status = await fetchProjectStatus(projectName);
      setProjectStatus(status);
    } catch (err) {
      lastHydratedRef.current = "";
      setBootError(err.message || "Failed to connect to project MCP servers.");
    } finally {
      setBootingProject(false);
    }
  }, []);

  const refreshProjectsList = useCallback(async () => {
    const data = await fetchProjects();
    const list = data.projects || [];
    setProjects(list);
    setMutationsAllowed(data.mutations_allowed === true);
    setPublicMode(data.public_mode === true);
    setCloudVaultEnabled(data.cloud_vault_enabled === true);
    setVaultError(data.vault_error || "");
    return data;
  }, []);

  useEffect(() => {
    if (!authReady) return;
    let cancelled = false;

    (async () => {
      try {
        const data = await refreshProjectsList();
        if (cancelled) return;
        const list = data.projects || [];
        const current = activeProjectRef.current;
        const stillVisible = current && list.some((p) => p.name === current);
        const nextProject = stillVisible ? current : data.default_project || list[0]?.name || "";

        if (nextProject && nextProject !== current) {
          activeProjectRef.current = nextProject;
          setActiveProject(nextProject);
          setSessionId("");
          setMessages([]);
          setTraces([]);
          setLiveStatus("");
          setActiveServer("");
          setActiveTool("");
          await hydrateProject(nextProject);
        } else if (nextProject && lastHydratedRef.current !== nextProject) {
          await hydrateProject(nextProject);
        } else if (!nextProject) {
          activeProjectRef.current = "";
          lastHydratedRef.current = "";
          setActiveProject("");
          setProjectStatus(null);
        }
      } catch (err) {
        if (!cancelled) {
          setBootError(
            `Backend unreachable (${err.message}). Start FastAPI with: python -m uvicorn api:app --reload --port 8000`
          );
        }
      }
      if (!cancelled) {
        await loadReports();
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [authReady, authUserId, hydrateProject, loadReports, refreshProjectsList]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, liveStatus]);

  useEffect(() => {
    const onKeyDown = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if (e.key === "Escape") {
        setPaletteOpen(false);
        setConnectOpen(false);
        setAuthOpen(false);
        setModalReport({ filename: "", content: "" });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const handleProjectChange = async (newProject) => {
    if (newProject === activeProject || isStreaming) return;
    activeProjectRef.current = newProject;
    setActiveProject(newProject);
    setSessionId("");
    setMessages([]);
    setTraces([]);
    setLiveStatus("");
    setActiveServer("");
    setActiveTool("");
    await hydrateProject(newProject);
  };

  const handleProjectCreated = async (newProjectName) => {
    await refreshProjectsList();
    activeProjectRef.current = newProjectName;
    setActiveProject(newProjectName);
    setSessionId("");
    setMessages([]);
    setTraces([]);
    setLiveStatus("");
    await hydrateProject(newProjectName);
  };

  const handleDeleteProject = async (e, project) => {
    e.stopPropagation();
    if (isStreaming || project.readonly || projects.length <= 1) return;
    const confirmMsg = cloudVaultMode
      ? `Remove project '${project.name}' and its encrypted credentials from your account?`
      : `Remove project '${project.name}' from projects.json?`;
    if (!window.confirm(confirmMsg)) return;

    try {
      const res = await deleteProject(project.name);
      await refreshProjectsList();
      if (activeProject === project.name) {
        const nextProj = res.default_project;
        activeProjectRef.current = nextProj;
        setActiveProject(nextProj);
        setSessionId("");
        setMessages([]);
        setTraces([]);
        await hydrateProject(nextProj);
      }
    } catch (err) {
      setBootError(err.message || "Failed to delete project.");
    }
  };

  const handleSignOut = async () => {
    if (!supabase) return;
    abortRef.current?.abort();
    setIsStreaming(false);
    setActiveServer("");
    setActiveTool("");
    setLiveStatus("");
    setConnectOpen(false);
    await supabase.auth.signOut();
  };

  const handleResetChat = async () => {
    if (isStreaming) return;
    if (activeProject && sessionId) {
      try {
        await clearSession(activeProject, sessionId);
      } catch {
        // ignore
      }
    }
    setSessionId("");
    setMessages([]);
    setTraces([]);
    setLiveStatus("");
    setActiveServer("");
    setActiveTool("");
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
    setActiveServer("");
    setActiveTool("");
    setLiveStatus("Investigation halted by operator.");
  };

  const handleSend = async (customPrompt) => {
    const text = (customPrompt ?? prompt).trim();
    if (!text || isStreaming || !activeProject) return;

    const userMsg = { id: crypto.randomUUID(), role: "user", text };
    setMessages((prev) => [...prev, userMsg]);
    setPrompt("");
    setIsStreaming(true);
    setLiveStatus("Planning cross-server investigation...");

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamInvestigation({
        prompt: text,
        project: activeProject,
        sessionId,
        signal: controller.signal,
        onEvent: (ev) => {
          if (ev.type === "session") {
            setSessionId(ev.session_id);
          } else if (ev.type === "status") {
            setLiveStatus(ev.message);
          } else if (ev.type === "tool_call") {
            setActiveServer(ev.server);
            setActiveTool(ev.tool);
            setLiveStatus(`Executing ${ev.server}.${ev.tool}()`);
            setTraces((prev) => [
              ...prev,
              {
                id: crypto.randomUUID(),
                hop: ev.hop,
                server: ev.server,
                tool: ev.tool,
                args: ev.args,
                status: "running",
                startedAt: Date.now(),
                durationMs: null,
                preview: "",
                output: "",
              },
            ]);
          } else if (ev.type === "tool_result") {
            setActiveServer("");
            setActiveTool("");
            setLiveStatus("Correlating evidence...");
            setTraces((prev) => {
              const next = [...prev];
              const idx = next.findIndex(
                (t) => t.status === "running" && t.tool === ev.tool && t.server === ev.server
              );
              const targetIdx = idx !== -1 ? idx : next.length - 1;
              if (targetIdx >= 0) {
                const startedAt = next[targetIdx].startedAt || Date.now();
                next[targetIdx] = {
                  ...next[targetIdx],
                  status: ev.output?.startsWith("Error:") ? "error" : "done",
                  durationMs: Math.max(1, Date.now() - startedAt),
                  preview: ev.preview,
                  output: ev.output,
                };
              }
              return next;
            });
            if (ev.tool === "export_markdown_report") {
              loadReports();
            }
          } else if (ev.type === "answer") {
            setMessages((prev) => [
              ...prev,
              { id: crypto.randomUUID(), role: "assistant", text: ev.text },
            ]);
            setLiveStatus("");
          } else if (ev.type === "error") {
            setMessages((prev) => [
              ...prev,
              { id: crypto.randomUUID(), role: "error", text: ev.message },
            ]);
            setLiveStatus("");
          } else if (ev.type === "done") {
            setActiveServer("");
            setActiveTool("");
            setLiveStatus("");
          }
        },
      });
    } catch (err) {
      if (err.name !== "AbortError") {
        setMessages((prev) => [
          ...prev,
          { id: crypto.randomUUID(), role: "error", text: err.message || "Stream failed." },
        ]);
      }
    } finally {
      setIsStreaming(false);
      setActiveServer("");
      setActiveTool("");
      abortRef.current = null;
    }
  };

  const handleCopy = async (id, text) => {
    await navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  const handleOpenReport = async (filename) => {
    setModalReport({ filename, content: "" });
    try {
      const text = await fetchReportContent(filename);
      setModalReport({ filename, content: text });
    } catch (err) {
      setModalReport({ filename, content: `Error loading report: ${err.message}` });
    }
  };

  const handleDownloadReport = async (filename) => {
    const text =
      modalReport.filename === filename && modalReport.content
        ? modalReport.content
        : await fetchReportContent(filename);
    triggerDownload(filename, text);
  };

  const scenarios = INCIDENT_SCENARIOS[activeProject] || INCIDENT_SCENARIOS.default;
  const bannerError = bootError || vaultError;

  return (
    <div className="obsidian-shell">
      {/* Slim Top Command Bar */}
      <header className="topbar">
        <div className="topbar-left">
          <button
            type="button"
            className="icon-btn"
            onClick={() => setSidebarOpen((v) => !v)}
            title={sidebarOpen ? "Collapse sidebar" : "Expand sidebar"}
          >
            {sidebarOpen ? <PanelLeftClose size={15} /> : <PanelLeftOpen size={15} />}
          </button>

          <div className="brand">
            <span className="brand-mark">
              <TrisectLogo size={24} />
            </span>
            <span className="brand-name">Trisect</span>
            <span className="brand-sep">/</span>
            <span className="brand-project">{activeProject || "connecting"}</span>
          </div>
        </div>

        <div className="topbar-right">
          <button
            type="button"
            className="cmd-trigger"
            onClick={() => setPaletteOpen(true)}
            title="Open Command Palette (Ctrl+K)"
          >
            <Command size={12} />
            <span>Quick actions</span>
            <kbd>Ctrl K</kbd>
          </button>

          <button
            type="button"
            className="ghost-btn"
            onClick={handleResetChat}
            disabled={isStreaming}
          >
            <RotateCcw size={13} />
            <span>New Session</span>
          </button>

          {supabase && cloudVaultEnabled && (
            isSignedIn ? (
              <button
                type="button"
                className="ghost-btn"
                onClick={handleSignOut}
                title={userEmail ? `Signed in as ${userEmail} — click to sign out` : "Sign out"}
              >
                <LogOut size={13} />
                <span>{userEmail ? userEmail.split("@")[0] : "Sign out"}</span>
              </button>
            ) : (
              <button
                type="button"
                className="ghost-btn"
                onClick={() => setAuthOpen(true)}
              >
                <LogIn size={13} />
                <span>Sign in</span>
              </button>
            )
          )}
        </div>
      </header>

      {bannerError && (
        <div className="error-strip">
          <AlertTriangle size={14} />
          <span>{bannerError}</span>
        </div>
      )}

      {/* 3-Pane Workspace */}
      <div className={`workspace ${sidebarOpen ? "" : "sidebar-collapsed"}`}>
        {/* Left Navigation & Reports Rail */}
        {sidebarOpen && (
          <aside className="left-rail">
            <div className="rail-section">
              <div className="rail-heading-row">
                <div className="rail-heading">
                  <Layers size={12} />
                  <span>Projects</span>
                </div>
                {mutationsAllowed && (
                  <button
                    type="button"
                    className="icon-btn sm"
                    onClick={() => setConnectOpen(true)}
                    disabled={isStreaming}
                    title="Connect a new project"
                  >
                    <Plus size={12} />
                  </button>
                )}
              </div>

              <div className="project-list">
                {projects.map((p) => {
                  const isCurrent = p.name === activeProject;
                  const canDelete = mutationsAllowed && !p.readonly && projects.length > 1;
                  return (
                    <div
                      key={p.name}
                      className={`project-card ${isCurrent ? "active" : ""}`}
                      onClick={() => handleProjectChange(p.name)}
                      role="button"
                      tabIndex={0}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") handleProjectChange(p.name);
                      }}
                    >
                      <div className="project-card-top">
                        <span className={`proj-dot ${isCurrent && projectStatus ? "live" : ""}`} />
                        <span className="project-name">{p.name}</span>
                        {cloudVaultEnabled && !p.is_public && (
                          <Lock size={10} title="Private account project" />
                        )}
                        {p.is_default && <span className="mini-badge">default</span>}
                        {canDelete && (
                          <button
                            type="button"
                            className="proj-del-btn"
                            onClick={(e) => handleDeleteProject(e, p)}
                            title={`Remove ${p.name}`}
                          >
                            <Trash2 size={11} />
                          </button>
                        )}
                      </div>
                      <span className="project-stack">
                        {p.log_provider} · {p.db_type}
                      </span>
                    </div>
                  );
                })}

                {supabase && publicMode && cloudVaultEnabled && !isSignedIn && (
                  <button
                    type="button"
                    className="ghost-btn sm"
                    onClick={() => setAuthOpen(true)}
                    style={{ width: "100%", justifyContent: "center", marginTop: 4 }}
                  >
                    <LogIn size={12} />
                    <span>Sign in to connect repo</span>
                  </button>
                )}
              </div>
            </div>

            {projectStatus && (
              <div className="rail-section">
                <div className="rail-heading">
                  <FolderGit2 size={12} />
                  <span>Active Context</span>
                </div>
                <div className="context-card">
                  <div className="ctx-row">
                    <span>Repo</span>
                    <code title={projectStatus.github_repo}>
                      {projectStatus.github_repo.split("/")[1] || projectStatus.github_repo}
                    </code>
                  </div>
                  <div className="ctx-row">
                    <span>Logs</span>
                    <code>{projectStatus.log_provider}</code>
                  </div>
                  <div className="ctx-row">
                    <span>Database</span>
                    <code>{projectStatus.db_type}</code>
                  </div>
                </div>
              </div>
            )}

            <div className="rail-section rail-reports">
              <div className="rail-heading-row">
                <div className="rail-heading">
                  <FileText size={12} />
                  <span>Post-Mortems ({reports.length})</span>
                </div>
                <button
                  type="button"
                  className="icon-btn sm"
                  onClick={loadReports}
                  disabled={loadingReports}
                  title="Refresh reports"
                >
                  <RefreshCw size={12} className={loadingReports ? "spin" : ""} />
                </button>
              </div>
              <div className="rail-report-list">
                {reports.length === 0 ? (
                  <span className="rail-empty">No exported reports yet.</span>
                ) : (
                  reports.map((rep) => (
                    <button
                      key={`${rep.scope || "public"}:${rep.filename}`}
                      type="button"
                      className="rail-report-item"
                      onClick={() => handleOpenReport(rep.filename)}
                    >
                      <FileText size={12} />
                      <span className="rail-report-name">{rep.filename}</span>
                    </button>
                  ))
                )}
              </div>
            </div>
          </aside>
        )}

        {/* Center Triage Canvas */}
        <section className="center-canvas">
          <McpTopology
            projectStatus={projectStatus}
            booting={bootingProject}
            activeServer={activeServer}
            activeTool={activeTool}
            traces={traces}
          />

          <div className="canvas-scroll">
            {messages.length === 0 ? (
              <div className="launcher">
                <div className="launcher-header">
                  <span className="launcher-kicker">Autonomous Root-Cause Triage</span>
                  <h1>Investigate across logs, commits &amp; live schemas</h1>
                  <p>
                    Select an incident playbook below or describe a production symptom. Every tool
                    call streams live across your isolated MCP servers.
                  </p>
                </div>

                <div className="scenario-grid">
                  {scenarios.map((sc) => (
                    <button
                      key={sc.id}
                      type="button"
                      className="scenario-card"
                      onClick={() => handleSend(sc.prompt)}
                      disabled={isStreaming || bootingProject || !projectStatus}
                    >
                      <div className="scenario-top">
                        <span className={`sev-badge ${sc.sevClass}`}>{sc.severity}</span>
                        <ArrowRight size={13} className="scenario-arrow" />
                      </div>
                      <h3>{sc.title}</h3>
                      <p>{sc.summary}</p>
                      <div className="scenario-servers">
                        {sc.servers.includes("logs") && (
                          <span className="mini-srv srv-logs">
                            <Terminal size={10} /> Logs
                          </span>
                        )}
                        {sc.servers.includes("github") && (
                          <span className="mini-srv srv-github">
                            <GitBranch size={10} /> GitHub
                          </span>
                        )}
                        {sc.servers.includes("db") && (
                          <span className="mini-srv srv-db">
                            <Database size={10} /> DB
                          </span>
                        )}
                      </div>
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="feed">
                {messages.map((msg) => (
                  <article key={msg.id} className={`brief brief-${msg.role}`}>
                    <div className="brief-head">
                      <span className="brief-label">
                        {msg.role === "user"
                          ? "Incident Query"
                          : msg.role === "error"
                          ? "Runtime Error"
                          : "Root-Cause Analysis"}
                      </span>
                      {msg.role === "assistant" && (
                        <div className="brief-actions">
                          <button
                            type="button"
                            className="ghost-btn sm"
                            onClick={() => handleCopy(msg.id, msg.text)}
                          >
                            {copiedId === msg.id ? <Check size={12} /> : <Copy size={12} />}
                            {copiedId === msg.id ? "Copied" : "Copy"}
                          </button>
                          <button
                            type="button"
                            className="ghost-btn sm"
                            onClick={() =>
                              triggerDownload(`${activeProject || "incident"}-brief.md`, msg.text)
                            }
                          >
                            <Download size={12} /> Export .md
                          </button>
                        </div>
                      )}
                    </div>
                    <div className="brief-body markdown-prose">
                      {msg.role === "assistant" ? (
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.text}</ReactMarkdown>
                      ) : (
                        <p>{msg.text}</p>
                      )}
                    </div>
                  </article>
                ))}
              </div>
            )}

            {isStreaming && (
              <div className="stream-pill">
                <Loader2 size={13} className="spin" />
                <span>{liveStatus || "Investigating..."}</span>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          {/* Floating Obsidian Composer */}
          <div className="composer-wrap">
            <form
              className="composer-box"
              onSubmit={(e) => {
                e.preventDefault();
                handleSend();
              }}
            >
              <textarea
                rows={1}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    handleSend();
                  }
                }}
                placeholder={
                  projectStatus
                    ? `Ask the investigator about ${activeProject}... (Enter to run, Shift+Enter for newline)`
                    : "Waiting for MCP servers to initialize..."
                }
                disabled={isStreaming || bootingProject || !projectStatus}
              />
              {isStreaming ? (
                <button type="button" className="run-btn stop" onClick={handleStop}>
                  <Square size={13} /> Stop
                </button>
              ) : (
                <button
                  type="submit"
                  className="run-btn"
                  disabled={!prompt.trim() || bootingProject || !projectStatus}
                >
                  <Send size={13} /> Run
                </button>
              )}
            </form>
          </div>
        </section>

        {/* Right Live Telemetry Drawer */}
        <TracePanel traces={traces} isStreaming={isStreaming} />
      </div>

      {/* Rendered Markdown Report Modal */}
      <ReportModal
        filename={modalReport.filename}
        content={modalReport.content}
        onClose={() => setModalReport({ filename: "", content: "" })}
        onDownload={handleDownloadReport}
      />

      <ConnectProjectModal
        open={connectOpen}
        onClose={() => setConnectOpen(false)}
        onCreated={handleProjectCreated}
        cloudVaultMode={cloudVaultMode}
      />

      <AuthModal open={authOpen} onClose={() => setAuthOpen(false)} />

      {/* Ctrl+K Command Palette */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        projects={projects}
        activeProject={activeProject}
        scenarios={scenarios}
        reports={reports}
        onSelectProject={handleProjectChange}
        onRunScenario={(p) => handleSend(p)}
        onResetSession={handleResetChat}
        onOpenReport={handleOpenReport}
        onOpenConnect={mutationsAllowed ? () => setConnectOpen(true) : null}
      />
    </div>
  );
}
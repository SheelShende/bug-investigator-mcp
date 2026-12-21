import { useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Bug,
  Send,
  Square,
  RotateCcw,
  Sparkles,
  Copy,
  Check,
  Download,
  AlertTriangle,
  Terminal,
  GitBranch,
  Database,
  Loader2,
} from "lucide-react";
import TracePanel from "./components/TracePanel";
import {
  clearSession,
  fetchProjectStatus,
  fetchProjects,
  fetchReportContent,
  fetchReports,
  streamInvestigation,
} from "./lib/api";

const SAMPLE_PROMPTS = {
  "demo-shop": [
    "Users are hitting 500 errors on checkout. Investigate the logs, find the offending commit, verify the DB schema, and export a post-mortem named checkout_500_report.",
    "Summarize the log error counts and list which users from the error logs exist in the database.",
    "Inspect the latest 3 commits and check if any changed files touch SQL queries.",
  ],
  default: [
    "Check the latest logs from the last 72 hours for any errors or warnings, inspect the latest 3 commits, and verify the database schema.",
    "List all tables in the active database and check recent commits for any schema-related changes.",
    "Search the logs for 500 errors or exceptions and summarize what might be failing.",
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
  const [projects, setProjects] = useState([]);
  const [activeProject, setActiveProject] = useState("");
  const [projectStatus, setProjectStatus] = useState(null);
  const [bootingProject, setBootingProject] = useState(false);
  const [bootError, setBootError] = useState("");

  const [sessionId, setSessionId] = useState("");
  const [messages, setMessages] = useState([]);
  const [traces, setTraces] = useState([]);
  const [prompt, setPrompt] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [liveStatus, setLiveStatus] = useState("");
  const [copiedId, setCopiedId] = useState(null);

  const [reports, setReports] = useState([]);
  const [loadingReports, setLoadingReports] = useState(false);
  const [selectedReport, setSelectedReport] = useState("");
  const [reportContent, setReportContent] = useState("");

  const abortRef = useRef(null);
  const chatEndRef = useRef(null);

  const loadReports = useCallback(async () => {
    setLoadingReports(true);
    try {
      const data = await fetchReports();
      setReports(data.reports || []);
    } catch {
      // ignore if backend not up yet
    } finally {
      setLoadingReports(false);
    }
  }, []);

  const hydrateProject = useCallback(async (projectName) => {
    setBootingProject(true);
    setBootError("");
    setProjectStatus(null);
    try {
      const status = await fetchProjectStatus(projectName);
      setProjectStatus(status);
    } catch (err) {
      setBootError(err.message || "Failed to connect to project MCP servers.");
    } finally {
      setBootingProject(false);
    }
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const data = await fetchProjects();
        const list = data.projects || [];
        setProjects(list);
        const initial = data.default_project || list[0]?.name || "";
        if (initial) {
          setActiveProject(initial);
          await hydrateProject(initial);
        }
      } catch (err) {
        setBootError(
          `Cannot reach FastAPI backend (${err.message}). Make sure uvicorn is running on port 8000.`
        );
      }
      await loadReports();
    })();
  }, [hydrateProject, loadReports]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, liveStatus]);

  const handleProjectChange = async (newProject) => {
    if (newProject === activeProject || isStreaming) return;
    setActiveProject(newProject);
    setSessionId("");
    setMessages([]);
    setTraces([]);
    setLiveStatus("");
    await hydrateProject(newProject);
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
  };

  const handleStop = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
    setLiveStatus("Investigation stopped by user.");
  };

  const handleSend = async (customPrompt) => {
    const text = (customPrompt ?? prompt).trim();
    if (!text || isStreaming || !activeProject) return;

    const userMsg = { id: crypto.randomUUID(), role: "user", text };
    setMessages((prev) => [...prev, userMsg]);
    setPrompt("");
    setIsStreaming(true);
    setLiveStatus("Routing investigation to MCP servers...");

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
            setLiveStatus(`Calling [${ev.server}] ${ev.tool}...`);
            setTraces((prev) => [
              ...prev,
              {
                id: crypto.randomUUID(),
                hop: ev.hop,
                server: ev.server,
                tool: ev.tool,
                args: ev.args,
                status: "running",
                preview: "",
                output: "",
              },
            ]);
          } else if (ev.type === "tool_result") {
            setTraces((prev) => {
              const next = [...prev];
              const idx = next.findIndex(
                (t) => t.status === "running" && t.tool === ev.tool && t.server === ev.server
              );
              const targetIdx = idx !== -1 ? idx : next.length - 1;
              if (targetIdx >= 0) {
                next[targetIdx] = {
                  ...next[targetIdx],
                  status: ev.output?.startsWith("Error:") ? "error" : "done",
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
      abortRef.current = null;
    }
  };

  const handleCopy = async (id, text) => {
    await navigator.clipboard.writeText(text);
    setCopiedId(id);
    setTimeout(() => setCopiedId(null), 1500);
  };

  const handleSelectReport = async (filename) => {
    setSelectedReport(filename);
    try {
      const text = await fetchReportContent(filename);
      setReportContent(text);
    } catch (err) {
      setReportContent(`Error loading report: ${err.message}`);
    }
  };

  const handleDownloadReport = async (filename) => {
    const text =
      selectedReport === filename && reportContent
        ? reportContent
        : await fetchReportContent(filename);
    triggerDownload(filename, text);
  };

  const sampleList = SAMPLE_PROMPTS[activeProject] || SAMPLE_PROMPTS.default;
  const serverCounts = projectStatus?.servers || {};

  return (
    <div className="console-shell">
      <header className="topbar">
        <div className="brand">
          <div className="brand-icon">
            <Bug size={18} />
          </div>
          <div>
            <h1>Bug Investigator</h1>
            <span className="brand-sub">Multi-Server MCP Triage Console</span>
          </div>
        </div>

        <div className="topbar-controls">
          <label className="project-picker">
            <span>Project</span>
            <select
              value={activeProject}
              onChange={(e) => handleProjectChange(e.target.value)}
              disabled={isStreaming || projects.length === 0}
            >
              {projects.map((p) => (
                <option key={p.name} value={p.name}>
                  {p.name} ({p.log_provider} · {p.db_type})
                </option>
              ))}
            </select>
          </label>

          <div className="server-pills">
            {bootingProject ? (
              <span className="pill pill-booting">
                <Loader2 size={12} className="spin" /> Booting MCP servers...
              </span>
            ) : (
              <>
                <span className={`pill ${serverCounts.logs ? "pill-ok" : "pill-off"}`}>
                  <Terminal size={12} /> Logs ({serverCounts.logs?.length || 0})
                </span>
                <span className={`pill ${serverCounts.github ? "pill-ok" : "pill-off"}`}>
                  <GitBranch size={12} /> GitHub ({serverCounts.github?.length || 0})
                </span>
                <span className={`pill ${serverCounts.db ? "pill-ok" : "pill-off"}`}>
                  <Database size={12} /> DB ({serverCounts.db?.length || 0})
                </span>
              </>
            )}
          </div>

          <button
            type="button"
            className="reset-btn"
            onClick={handleResetChat}
            disabled={isStreaming}
            title="Start a fresh investigation"
          >
            <RotateCcw size={14} /> New Session
          </button>
        </div>
      </header>

      {bootError && (
        <div className="banner-error">
          <AlertTriangle size={15} />
          <span>{bootError}</span>
        </div>
      )}

      {projectStatus && (
        <div className="context-strip">
          <span>
            <strong>Repo:</strong> {projectStatus.github_repo}
          </span>
          <span>
            <strong>Logs:</strong> {projectStatus.log_provider} ({projectStatus.log_target})
          </span>
          <span>
            <strong>DB:</strong> {projectStatus.db_type} ({projectStatus.db_target})
          </span>
          {projectStatus.schema_warning && (
            <span className="warn-text">Schema warning: {projectStatus.schema_warning}</span>
          )}
        </div>
      )}

      <main className="workspace">
        <section className="chat-column">
          <div className="chat-scroll">
            {messages.length === 0 ? (
              <div className="empty-state">
                <div className="empty-badge">
                  <Sparkles size={14} /> Ready to triage {activeProject || "incident"}
                </div>
                <h2>Investigate across logs, commits, and live schemas</h2>
                <p>
                  Describe a production bug below or launch a sample triage query to watch Gemini
                  correlate evidence across all three MCP servers.
                </p>
                <div className="sample-grid">
                  {sampleList.map((sample, i) => (
                    <button
                      key={i}
                      type="button"
                      className="sample-chip"
                      onClick={() => handleSend(sample)}
                      disabled={isStreaming || bootingProject || !projectStatus}
                    >
                      {sample}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              <div className="message-list">
                {messages.map((msg) => (
                  <article key={msg.id} className={`msg msg-${msg.role}`}>
                    <div className="msg-header">
                      <span className="msg-role">
                        {msg.role === "user"
                          ? "Operator"
                          : msg.role === "error"
                          ? "System Error"
                          : "Bug Investigator"}
                      </span>
                      {msg.role === "assistant" && (
                        <div className="msg-actions">
                          <button
                            type="button"
                            className="small-btn"
                            onClick={() => handleCopy(msg.id, msg.text)}
                          >
                            {copiedId === msg.id ? <Check size={12} /> : <Copy size={12} />}
                            {copiedId === msg.id ? "Copied" : "Copy"}
                          </button>
                          <button
                            type="button"
                            className="small-btn"
                            onClick={() =>
                              triggerDownload(`${activeProject || "incident"}-report.md`, msg.text)
                            }
                          >
                            <Download size={12} /> .md
                          </button>
                        </div>
                      )}
                    </div>
                    <div className="msg-content">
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
              <div className="live-indicator">
                <Loader2 size={14} className="spin" />
                <span>{liveStatus || "Investigating..."}</span>
              </div>
            )}
            <div ref={chatEndRef} />
          </div>

          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              handleSend();
            }}
          >
            <textarea
              rows={2}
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
                  ? `Describe an incident in ${activeProject}... (Enter to send, Shift+Enter for newline)`
                  : "Waiting for MCP servers to connect..."
              }
              disabled={isStreaming || bootingProject || !projectStatus}
            />
            {isStreaming ? (
              <button type="button" className="send-btn stop" onClick={handleStop}>
                <Square size={15} /> Stop
              </button>
            ) : (
              <button
                type="submit"
                className="send-btn"
                disabled={!prompt.trim() || bootingProject || !projectStatus}
              >
                <Send size={15} /> Investigate
              </button>
            )}
          </form>
        </section>

        <TracePanel
          traces={traces}
          reports={reports}
          selectedReport={selectedReport}
          reportContent={reportContent}
          loadingReports={loadingReports}
          onRefreshReports={loadReports}
          onSelectReport={handleSelectReport}
          onDownloadReport={handleDownloadReport}
        />
      </main>
    </div>
  );
}
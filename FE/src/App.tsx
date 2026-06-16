import { useEffect, useMemo, useState, type FormEvent } from "react";
import {
  buildArtifactViewerUrl,
  downloadArtifact,
  fetchArtifactText,
  fetchArtifacts,
  fetchJob,
  loginAdmin,
  submitGeneration,
} from "./api";
import type { ArtifactItem, InteractiveDeck, JobArtifactsResponse, JobStatusResponse, TopicRequestPayload } from "./types";

const DEFAULT_SUBTOPICS = [
  "Kelvin-Planck Statement",
  "Clausius Statement",
  "Entropy",
  "Irreversibility",
  "Heat Engines",
];

const STAGES = ["learning_plan", "slides", "mcqs", "quiz", "package"];

export default function App() {
  const artifactRoute = parseArtifactRoute(window.location.pathname);
  if (artifactRoute) {
    return <ArtifactViewer jobId={artifactRoute.jobId} artifactName={artifactRoute.artifactName} />;
  }
  return <GenerationConsole />;
}

function GenerationConsole() {
  const [session, setSession] = useState(() => window.localStorage.getItem("acadflip_admin_token"));
  const [topic, setTopic] = useState("Second Law of Thermodynamics");
  const [subtopicsText, setSubtopicsText] = useState(DEFAULT_SUBTOPICS.join("\n"));
  const [targetAudience, setTargetAudience] = useState("2nd year Mechanical Engineering");
  const [lectureNotes, setLectureNotes] = useState("");
  const [referenceMaterial, setReferenceMaterial] = useState("");
  const [difficultyOverride, setDifficultyOverride] = useState("");
  const [forceRegenerate, setForceRegenerate] = useState(false);
  const [jobId, setJobId] = useState<string | null>(null);
  const [job, setJob] = useState<JobStatusResponse | null>(null);
  const [artifacts, setArtifacts] = useState<JobArtifactsResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const requestPayload = useMemo<TopicRequestPayload>(() => {
    const subtopics = subtopicsText
      .split("\n")
      .map((item) => item.trim())
      .filter(Boolean);
    return {
      topic,
      subtopics,
      target_audience: targetAudience,
      lecture_notes: lectureNotes.trim() || null,
      reference_material: referenceMaterial.trim() || null,
      difficulty_override: difficultyOverride.trim() || null,
      force_regenerate: forceRegenerate,
    };
  }, [difficultyOverride, forceRegenerate, lectureNotes, referenceMaterial, subtopicsText, targetAudience, topic]);

  useEffect(() => {
    if (!jobId) {
      return;
    }

    let cancelled = false;
    let timer: number | undefined;

    const load = async () => {
      try {
        const next = await fetchJob(jobId);
        if (cancelled) {
          return;
        }
        setJob(next);
        if (next.state === "completed") {
          const nextArtifacts = await fetchArtifacts(jobId);
          if (!cancelled) {
            setArtifacts(nextArtifacts);
            setNotice("Module ready. Open an artifact to review the generated content.");
          }
          if (timer) {
            window.clearInterval(timer);
          }
        }
        if (next.state === "failed" && timer) {
          window.clearInterval(timer);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Unknown job polling error");
        }
      }
    };

    void load();
    timer = window.setInterval(load, 2000);

    return () => {
      cancelled = true;
      if (timer) {
        window.clearInterval(timer);
      }
    };
  }, [jobId]);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    setArtifacts(null);
    try {
      const response = await submitGeneration(requestPayload);
      setJobId(response.job_id);
      setJob({
        job_id: response.job_id,
        state: response.status,
        completed_stages: [],
      });
      setNotice(
        response.reused
          ? `Reused completed module for ${response.request_key ?? "this topic and audience"}.`
          : `Queued job ${response.job_id}.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Generation request failed");
    } finally {
      setBusy(false);
    }
  };

  const metricCost = Number(job?.metrics_summary?.cost_per_run_usd ?? 0);
  const finalCost = artifacts?.cost_per_run_usd ?? (metricCost > 0 ? metricCost : null);
  const completed = job?.state === "completed";

  if (!session) {
    return <LoginScreen onLogin={(token) => setSession(token)} />;
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div>
          <p className="eyebrow">AcadFlip Studio</p>
          <h1>Build a teaching module</h1>
        </div>
        <div className="topbar-meta">
          <button
            className="ghost-button"
            type="button"
            onClick={() => {
              window.localStorage.removeItem("acadflip_admin_token");
              setSession(null);
            }}
          >
            Sign out
          </button>
          <span>{jobId ? `Job ${jobId.slice(0, 8)}` : "No active job"}</span>
          <span className={`state-pill state-${job?.state ?? "idle"}`}>{job?.state ?? "idle"}</span>
        </div>
      </header>

      <main className="console-layout">
        <section className="panel generator-panel">
          <div className="section-heading">
            <p className="eyebrow">Input</p>
            <h2>Module brief</h2>
          </div>
          <form className="form-grid" onSubmit={handleSubmit}>
            <label>
              <span>Topic</span>
              <input value={topic} onChange={(event) => setTopic(event.target.value)} />
            </label>
            <label>
              <span>Target audience</span>
              <input value={targetAudience} onChange={(event) => setTargetAudience(event.target.value)} />
            </label>
            <label className="full">
              <span>Subtopics</span>
              <textarea value={subtopicsText} onChange={(event) => setSubtopicsText(event.target.value)} rows={5} />
            </label>
            <label className="full">
              <span>Lecture notes</span>
              <textarea value={lectureNotes} onChange={(event) => setLectureNotes(event.target.value)} rows={4} />
            </label>
            <label className="full">
              <span>Reference material</span>
              <textarea
                value={referenceMaterial}
                onChange={(event) => setReferenceMaterial(event.target.value)}
                rows={4}
              />
            </label>
            <label>
              <span>Difficulty override</span>
              <input value={difficultyOverride} onChange={(event) => setDifficultyOverride(event.target.value)} />
            </label>
            <label className="check-row">
              <input
                checked={forceRegenerate}
                onChange={(event) => setForceRegenerate(event.target.checked)}
                type="checkbox"
              />
              <span>Regenerate even if this topic and audience already exist</span>
            </label>
            <div className="form-actions">
              <button type="submit" disabled={busy}>
                {busy ? "Submitting..." : "Generate module"}
              </button>
            </div>
          </form>
          {error ? <p className="message error">{error}</p> : null}
          {notice ? <p className="message">{notice}</p> : null}
        </section>

        <aside className="panel status-panel">
          <div className="section-heading">
            <p className="eyebrow">Status</p>
            <h2>{completed ? "Ready to review" : "Generation state"}</h2>
          </div>

          <div className="status-orbit">
            <span>{completed ? "Ready" : job?.state ?? "Idle"}</span>
          </div>

          <div className="stack">
            <div className="kv">
              <span>Current stage</span>
              <strong>{job?.current_stage ?? "n/a"}</strong>
            </div>
            <div className="kv">
              <span>Completed</span>
              <strong>
                {job?.completed_stages?.length ?? 0}/{STAGES.length}
              </strong>
            </div>
            {finalCost !== null ? (
              <div className="kv cost-line">
                <span>Final cost</span>
                <strong>${finalCost.toFixed(8)}</strong>
              </div>
            ) : null}
            {job?.error ? (
              <div className="kv error-line">
                <span>Error</span>
                <strong>{job.error}</strong>
              </div>
            ) : null}
          </div>

          <div className="stage-track" aria-label="Generation stages">
            {STAGES.map((stage) => {
              const done = job?.completed_stages?.includes(stage);
              const active = job?.current_stage === stage && !done;
              return (
                <div className={`stage-step ${done ? "done" : ""} ${active ? "active" : ""}`} key={stage}>
                  <span />
                  <strong>{formatName(stage)}</strong>
                </div>
              );
            })}
          </div>

          {completed && artifacts ? <ArtifactLaunchpad jobId={artifacts.job_id} artifacts={artifacts.artifacts} /> : null}
        </aside>
      </main>
    </div>
  );
}

function LoginScreen({ onLogin }: { onLogin: (token: string) => void }) {
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleLogin = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await loginAdmin(username, password);
      window.localStorage.setItem("acadflip_admin_token", response.token);
      onLogin(response.token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="login-shell">
      <section className="panel login-panel">
        <div className="section-heading">
          <p className="eyebrow">AcadFlip Admin</p>
          <h1>Sign in</h1>
        </div>
        <form className="login-form" onSubmit={handleLogin}>
          <label>
            <span>Username</span>
            <input value={username} onChange={(event) => setUsername(event.target.value)} />
          </label>
          <label>
            <span>Password</span>
            <input value={password} onChange={(event) => setPassword(event.target.value)} type="password" />
          </label>
          <button type="submit" disabled={busy}>
            {busy ? "Signing in..." : "Sign in"}
          </button>
        </form>
        {error ? <p className="message error">{error}</p> : null}
      </section>
    </div>
  );
}

function ArtifactLaunchpad({ jobId, artifacts }: { jobId: string; artifacts: ArtifactItem[] }) {
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const featured = artifacts.filter((artifact) =>
    ["deck.json", "slides.json", "learning_plan.json", "mcqs.json", "quiz.json"].includes(artifact.name),
  );
  const secondary = artifacts.filter((artifact) => !featured.some((item) => item.name === artifact.name));
  return (
    <div className="artifact-launchpad">
      <h3>Artifacts</h3>
      <div className="artifact-links">
        {[...featured, ...secondary].map((artifact) => (
          <div className="artifact-chip" key={artifact.name}>
            <a href={buildArtifactViewerUrl(jobId, artifact.name)} rel="noreferrer" target="_blank">
              <span>{artifactLabel(artifact.name)}</span>
              <small>{Math.max(1, Math.round(artifact.size_bytes / 1024))} KB</small>
            </a>
            <button
              className="ghost-button compact-button"
              type="button"
              onClick={() => {
                setDownloadError(null);
                void downloadArtifact(jobId, artifact.name).catch((err) => {
                  setDownloadError(err instanceof Error ? err.message : "Download failed");
                });
              }}
            >
              Download
            </button>
          </div>
        ))}
      </div>
      {downloadError ? <p className="message error">{downloadError}</p> : null}
    </div>
  );
}

function ArtifactViewer({ jobId, artifactName }: { jobId: string; artifactName: string }) {
  const [content, setContent] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchArtifactText(jobId, artifactName)
      .then((text) => {
        if (!cancelled) {
          setContent(text);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Artifact failed to load");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [artifactName, jobId]);

  const parsed = useMemo(() => parseArtifact(content, artifactName), [artifactName, content]);

  return (
    <div className="viewer-shell">
      <header className="viewer-hero">
        <p className="eyebrow">Artifact</p>
        <h1>{artifactLabel(artifactName)}</h1>
        <div className="viewer-meta">
          <span>Job {jobId}</span>
          <span>{artifactName}</span>
          <button
            className="ghost-button"
            type="button"
            onClick={() => {
              setDownloadError(null);
              void downloadArtifact(jobId, artifactName).catch((err) => {
                setDownloadError(err instanceof Error ? err.message : "Download failed");
              });
            }}
          >
            Download
          </button>
        </div>
      </header>

      {error ? <p className="message error">{error}</p> : null}
      {downloadError ? <p className="message error">{downloadError}</p> : null}
      {!content && !error ? <p className="message">Loading artifact...</p> : null}
      {parsed ? <ArtifactBody artifactName={artifactName} parsed={parsed} /> : null}
    </div>
  );
}

function ArtifactBody({ artifactName, parsed }: { artifactName: string; parsed: ParsedArtifact }) {
  if (parsed.kind === "deck") {
    return <DeckView deck={parsed.deck} />;
  }
  if (parsed.kind === "csv") {
    return <CsvView rows={parsed.rows} />;
  }
  if (parsed.kind === "json") {
    return <JsonArtifactView artifactName={artifactName} payload={parsed.payload} />;
  }
  return <pre className="code-block">{parsed.text}</pre>;
}

function DeckView({ deck }: { deck: InteractiveDeck }) {
  return (
    <main className="deck-view">
      <section className="deck-summary">
        <div>
          <p className="eyebrow">Teaching module</p>
          <h2>{deck.metadata.topic}</h2>
          <p>{deck.metadata.estimated_duration} · {deck.metadata.difficulty}</p>
        </div>
        <div className="summary-stats">
          <strong>{deck.learning_objectives.length}</strong>
          <span>objectives</span>
          <strong>{deck.slides.length}</strong>
          <span>slides</span>
        </div>
      </section>

      <section className="viewer-section">
        <h3>Learning objectives</h3>
        <div className="objective-grid">
          {deck.learning_objectives.map((item) => (
            <article className="objective-card" key={item.id}>
              <span>{item.id}</span>
              <h4>{item.taxonomy_level}</h4>
              <p>{item.text}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="viewer-section">
        <h3>Lesson plan</h3>
        <div className="timeline">
          {deck.lesson_plan.map((item) => (
            <article className="timeline-item" key={`${item.section}-${item.duration_min}`}>
              <strong>{item.section}</strong>
              <span>{item.duration_min} min</span>
              <p>Linked objectives: {item.linked_los.join(", ")}</p>
            </article>
          ))}
        </div>
      </section>

      <SlideGallery slides={deck.slides} />

      <section className="assessment-grid">
        <AssessmentList title="MCQs" items={deck.mcqs} />
        <AssessmentList title="Quiz" items={deck.quiz} />
      </section>
    </main>
  );
}

function SlideGallery({ slides }: { slides: InteractiveDeck["slides"] }) {
  return (
    <section className="viewer-section">
      <h3>Slides</h3>
      <div className="slide-gallery">
        {slides.map((slide, index) => (
          <article className="slide-card" key={slide.slide_id}>
            <div className="slide-number">{String(index + 1).padStart(2, "0")}</div>
            <p className="eyebrow">{slide.slide_type}</p>
            <h4>{slide.title}</h4>
            <p>{slide.teaching_explanation}</p>
            <TagList items={slide.formulas} title="Formulas" />
            <TagList items={slide.examples} title="Examples" />
            <TagList items={slide.checkpoints} title="Checkpoints" />
          </article>
        ))}
      </div>
    </section>
  );
}

function AssessmentList({ title, items }: { title: string; items: unknown[] }) {
  return (
    <section className="viewer-section">
      <h3>{title}</h3>
      <div className="assessment-list">
        {items.map((item, index) => {
          const record = isRecord(item) ? item : {};
          return (
            <article className="assessment-card" key={`${title}-${index}`}>
              <span>{index + 1}</span>
              <h4>{String(record.question ?? "")}</h4>
              {Array.isArray(record.options) ? <p>{record.options.join(" | ")}</p> : null}
              {"correct_option" in record ? <p className="answer">Correct: {String(record.correct_option)}</p> : null}
              {"sample_answer" in record ? <p>{String(record.sample_answer)}</p> : null}
              {"explanation" in record ? <p>{String(record.explanation)}</p> : null}
            </article>
          );
        })}
      </div>
    </section>
  );
}

function JsonArtifactView({ artifactName, payload }: { artifactName: string; payload: unknown }) {
  const deck = coerceDeck(payload);
  if (deck) {
    return <DeckView deck={deck} />;
  }
  const slides = isRecord(payload) && Array.isArray(payload.slides) ? payload.slides : null;
  if (artifactName === "slides.json" && slides) {
    return <SlideGallery slides={slides as InteractiveDeck["slides"]} />;
  }
  return <pre className="code-block">{JSON.stringify(payload, null, 2)}</pre>;
}

function CsvView({ rows }: { rows: string[][] }) {
  const [header, ...body] = rows;
  return (
    <main className="viewer-section">
      <h3>Table</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>{header.map((cell) => <th key={cell}>{cell}</th>)}</tr>
          </thead>
          <tbody>
            {body.map((row, index) => (
              <tr key={index}>
                {row.map((cell, cellIndex) => <td key={`${index}-${cellIndex}`}>{cell}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </main>
  );
}

function TagList({ title, items }: { title: string; items: string[] }) {
  if (!items.length) {
    return null;
  }
  return (
    <div className="tag-group">
      <strong>{title}</strong>
      <div>
        {items.map((item) => (
          <span key={item}>{item}</span>
        ))}
      </div>
    </div>
  );
}

type ParsedArtifact =
  | { kind: "deck"; deck: InteractiveDeck }
  | { kind: "json"; payload: unknown }
  | { kind: "csv"; rows: string[][] }
  | { kind: "text"; text: string };

function parseArtifact(content: string | null, artifactName: string): ParsedArtifact | null {
  if (!content) {
    return null;
  }
  if (artifactName.endsWith(".csv")) {
    return { kind: "csv", rows: parseCsv(content) };
  }
  if (artifactName.endsWith(".json")) {
    const payload = JSON.parse(content);
    const deck = coerceDeck(payload);
    return deck ? { kind: "deck", deck } : { kind: "json", payload };
  }
  return { kind: "text", text: content };
}

function coerceDeck(payload: unknown): InteractiveDeck | null {
  if (!isRecord(payload)) {
    return null;
  }
  if (
    Array.isArray(payload.learning_objectives) &&
    Array.isArray(payload.lesson_plan) &&
    Array.isArray(payload.slides) &&
    Array.isArray(payload.mcqs) &&
    Array.isArray(payload.quiz) &&
    isRecord(payload.metadata)
  ) {
    return payload as unknown as InteractiveDeck;
  }
  if (isRecord(payload.deck)) {
    return coerceDeck(payload.deck);
  }
  return null;
}

function parseCsv(content: string): string[][] {
  return content
    .trim()
    .split(/\r?\n/)
    .map((line) => line.split(",").map((cell) => cell.trim()));
}

function parseArtifactRoute(pathname: string): { jobId: string; artifactName: string } | null {
  const match = pathname.match(/^\/jobs\/([^/]+)\/artifacts\/([^/]+)$/);
  if (!match) {
    return null;
  }
  return { jobId: decodeURIComponent(match[1]), artifactName: decodeURIComponent(match[2]) };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

function artifactLabel(name: string): string {
  return formatName(name.replace(/\.(json|csv)$/u, ""));
}

function formatName(name: string): string {
  return name
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

import { useEffect, useMemo, useRef, useState } from "react";
import { artifactMode } from "../../api/artifactMode";
import { useResource } from "../../api/useResource";
import { SkeletonCards } from "../../components/ui/primitives";
import { withBack } from "../studies/reading";
import { useStudyCards } from "../studies/useStudyCards";
import { StudyChart } from "./Charts";
import {
    groups,
    isReadable,
    readOverview,
    recordsGap,
    RESULTS,
    resultText,
    studyDate,
    UNSORTED,
    withUnlisted,
    type Filter,
    type Overview,
    type OverviewStudy,
} from "./model";
import { ResultIcon, ResultTag } from "./ResultTag";
import "./overview.css";

const TASKS_URL =
    "https://github.com/TaiwanCCyoyo/stock-research/tree/main/tasks/";
const studyHref = (id: string) => `#study/${encodeURIComponent(id)}`;

/** Home page: what past studies asked and found, one study open at the side. */
export function OverviewPage({ studyId }: { studyId?: string }) {
    return artifactMode(import.meta.env.VITE_ARTIFACT_MODE) ===
        "public-synthetic" ? (
        <DemoOverview />
    ) : (
        <SavedOverview studyId={studyId} />
    );
}

/** The public demonstration has no real studies, so it says so and lists none. */
function DemoOverview() {
    return (
        <div className="u-page">
            <p className="u-notice ov-gap">示範資料，不是真實研究結果。</p>
            <h1 className="u-title">研究總覽</h1>
            <p className="u-lede">
                示範版沒有放真實的研究，所以這裡是空的。其他頁面可以用虛構資料試操作。
            </p>
            <div className="u-actions ov-gap">
                <a className="u-btn u-btn-primary" href="#studies">
                    看示範研究卡片
                </a>
                <a className="u-btn" href="#markets">
                    看市場
                </a>
            </div>
        </div>
    );
}

function SavedOverview({ studyId }: { studyId?: string }) {
    const { state, retry } = useResource("research-overview", readOverview);
    const studies = useStudyCards();
    const { cards } = studies;
    const overview = useMemo(
        () =>
            state.status === "loaded"
                ? withUnlisted(state.data, (cards ?? []).filter(isReadable))
                : null,
        [state, cards],
    );
    if (state.status === "error")
        return (
            <div className="u-page">
                <h1 className="u-title">研究總覽</h1>
                <div className="u-card" role="alert">
                    <p>{state.message}</p>
                    <button className="u-btn u-btn-primary" onClick={retry}>
                        重新讀取
                    </button>
                </div>
            </div>
        );
    if (!overview)
        return (
            <div className="u-page u-wide">
                <h1 className="u-title">研究總覽</h1>
                <SkeletonCards count={4} label="正在讀取研究" />
            </div>
        );
    return (
        <LoadedOverview
            overview={overview}
            studyId={studyId}
            gap={recordsGap(overview, studies)}
            onRetry={studies.retry}
            reports={
                new Map((cards ?? []).map((card) => [card.id, card.reportHref]))
            }
        />
    );
}

function LoadedOverview({
    overview,
    studyId,
    gap,
    onRetry,
    reports,
}: {
    overview: Overview;
    studyId?: string;
    gap: ReturnType<typeof recordsGap>;
    onRetry: () => void;
    reports: Map<string, string | null>;
}) {
    const [filter, setFilter] = useState<Filter>({
        result: null,
        query: "",
        by: "method",
    });
    const list = useRef<HTMLDivElement>(null);
    const lastOpen = useRef<string | undefined>(undefined);
    const shown = groups(overview, filter);
    const open = overview.studies.find((study) => study.id === studyId);
    const count = (result: (typeof RESULTS)[number]) =>
        overview.studies.filter((study) => study.result === result).length;

    // Opening or closing the side panel reflows the list; keep the study in view.
    useEffect(() => {
        const target = open?.id ?? lastOpen.current;
        lastOpen.current = open?.id;
        if (!target) return;
        const tile = list.current?.querySelector(
            `[data-study="${CSS.escape(target)}"]`,
        );
        // On a narrow screen the open study replaces the list: start at its top.
        if (tile?.getClientRects().length)
            tile.scrollIntoView({ block: "nearest" });
        else if (open?.id) window.scrollTo(0, 0);
    }, [open?.id]);
    useEffect(() => {
        if (!open) return;
        const close = (event: KeyboardEvent) => {
            if (event.key === "Escape") location.hash = "home";
        };
        window.addEventListener("keydown", close);
        return () => window.removeEventListener("keydown", close);
    }, [open]);

    const order = shown.flatMap((group) => group.studies);
    const step = (by: number) => {
        const at = order.findIndex((study) => study.id === open?.id);
        const next = order[(at + by + order.length) % order.length];
        if (next) location.hash = studyHref(next.id);
    };
    return (
        <div className={`ov-page${open ? " is-open" : ""}`}>
            <div className="ov-main">
                <h1 className="u-title">
                    {overview.studies.length} 題研究
                    {overview.headline && `，${overview.headline}`}
                </h1>
                <p className="u-lede">
                    每一格是一題研究，點開看答案和圖。{count("沒過關")}{" "}
                    題沒過關，
                    {count("有線索")} 題留下線索但還沒確認。
                </p>
                {gap &&
                    (gap.kind === "unchecked" ? (
                        <div className="u-notice ov-gap" role="status">
                            {gap.text}
                            <button className="u-btn" onClick={onRetry}>
                                重新讀取
                            </button>
                            <a href="#studies">看研究卡片清單</a>
                        </div>
                    ) : (
                        <p className="u-muted ov-gap" role="status">
                            {gap.text}
                        </p>
                    ))}
                <div className="ov-tools">
                    <button
                        aria-pressed={!filter.result}
                        onClick={() => setFilter({ ...filter, result: null })}
                    >
                        全部 {overview.studies.length}
                    </button>
                    {RESULTS.filter(count).map((result) => (
                        <button
                            key={result}
                            aria-pressed={filter.result === result}
                            onClick={() => setFilter({ ...filter, result })}
                        >
                            <ResultTag result={result} /> {count(result)}
                        </button>
                    ))}
                    <span className="ov-space" />
                    {(["method", "month"] as const).map((by) => (
                        <button
                            key={by}
                            aria-pressed={filter.by === by}
                            onClick={() => setFilter({ ...filter, by })}
                        >
                            {by === "method" ? "依方法" : "依時間"}
                        </button>
                    ))}
                    <input
                        type="search"
                        aria-label="找研究"
                        placeholder="找研究，例如停損"
                        value={filter.query}
                        onChange={(event) =>
                            setFilter({ ...filter, query: event.target.value })
                        }
                    />
                </div>
                <div ref={list}>
                    {shown.map((group) => (
                        <section className="ov-group" key={group.id}>
                            <div>
                                <h2>{group.name}</h2>
                                <p className="u-muted">
                                    {group.studies.length} 題
                                </p>
                                {group.method && (
                                    <>
                                        <p>{group.method.summary}</p>
                                        {group.method.id !== UNSORTED.id && (
                                            <p className="ov-versus">
                                                和同期 0050 比：
                                                {group.method.vs_0050 ? (
                                                    <b>
                                                        {group.method.vs_0050}
                                                    </b>
                                                ) : (
                                                    "沒有列為主要比較"
                                                )}
                                            </p>
                                        )}
                                    </>
                                )}
                            </div>
                            <div className="ov-tiles">
                                {group.studies.map((study) => (
                                    <a
                                        key={study.id}
                                        href={studyHref(study.id)}
                                        data-study={study.id}
                                        aria-current={
                                            study.id === open?.id
                                                ? "true"
                                                : undefined
                                        }
                                        title={study.answer}
                                    >
                                        <ResultIcon result={study.result} />
                                        <span>
                                            {study.question}
                                            <small>
                                                {resultText(study.result)}，
                                                {studyDate(study.id).slice(
                                                    0,
                                                    7,
                                                )}
                                            </small>
                                        </span>
                                    </a>
                                ))}
                            </div>
                        </section>
                    ))}
                    {!shown.length && (
                        <p className="u-card" role="status">
                            沒有符合的研究，換個字或標籤試試。
                        </p>
                    )}
                </div>
            </div>
            {open && (
                <StudyPanel
                    key={open.id}
                    study={open}
                    method={
                        overview.methods.find((m) => m.id === open.method)
                            ?.name ?? ""
                    }
                    report={reports.get(open.id) ?? null}
                    onStep={step}
                />
            )}
        </div>
    );
}

function StudyPanel({
    study,
    method,
    report,
    onStep,
}: {
    study: OverviewStudy;
    method: string;
    report: string | null;
    onStep: (by: number) => void;
}) {
    const panel = useRef<HTMLElement>(null);
    useEffect(() => panel.current?.focus({ preventScroll: true }), []);
    const list = (items: string[]) => (
        <ul>
            {items.map((item) => (
                <li key={item}>{item}</li>
            ))}
        </ul>
    );
    return (
        <aside
            className="ov-panel"
            aria-label="研究內容"
            tabIndex={-1}
            ref={panel}
        >
            <div className="ov-panel-top">
                <ResultTag result={study.result} />
                <span className="u-muted">
                    {method}，{studyDate(study.id)}
                </span>
                <button onClick={() => onStep(-1)} aria-label="上一題">
                    ↑
                </button>
                <button onClick={() => onStep(1)} aria-label="下一題">
                    ↓
                </button>
                <a href="#home">關閉</a>
            </div>
            <h2>{study.question}</h2>
            <p className="ov-answer">{study.answer}</p>
            {study.charts?.map((chart) => (
                <StudyChart key={chart.title} chart={chart} />
            ))}
            {study.result && (
                <>
                    <h3>和同期 0050 比</h3>
                    <p>{study.vs_0050 ?? "沒有列為主要比較"}。</p>
                </>
            )}
            {study.seen && (
                <>
                    <h3>看到什麼</h3>
                    {list(study.seen)}
                </>
            )}
            {study.not_this.length > 0 && (
                <>
                    <h3>不能怎麼解讀</h3>
                    {list(study.not_this)}
                </>
            )}
            {study.after && (
                <>
                    <h3>後來呢</h3>
                    <p>
                        {study.after.text}
                        {study.after.study && (
                            <>
                                {" "}
                                <a href={studyHref(study.after.study)}>
                                    看那一題
                                </a>
                            </>
                        )}
                    </p>
                </>
            )}
            {study.period && (
                <p className="u-muted ov-period">資料期間：{study.period}</p>
            )}
            <a
                className="u-btn u-btn-primary"
                href={
                    report
                        ? withBack(report, studyHref(study.id))
                        : TASKS_URL + study.id
                }
                {...(report ? {} : { target: "_blank", rel: "noreferrer" })}
            >
                {report ? "看完整報告" : "到 GitHub 看原始紀錄 ↗"}
            </a>
        </aside>
    );
}

import { artifactMode } from "../../api/artifactMode.ts";

/** tasks/research-overview.json, served by GET /research-overview
 *  (docs/en/research-overview.md). */
export const RESULTS = [
    "有線索",
    "沒過關",
    "分不出來",
    "結果不一致",
    "只描述",
    "還沒有答案",
    "找不到報告",
] as const;
export type Result = (typeof RESULTS)[number];

export interface BarChart {
    kind: "bars";
    title: string;
    unit: string;
    signed: boolean;
    rows: { label: string; value: number; baseline?: boolean }[];
}
export interface RangeChart {
    kind: "range";
    title: string;
    unit: string;
    useful: number;
    rows: { label: string; value: number; low: number; high: number }[];
}
export type Chart = BarChart | RangeChart;

export interface OverviewStudy {
    id: string;
    method: string;
    question: string;
    answer: string;
    /** null: has a study card but no entry in the overview file yet. */
    result: Result | null;
    vs_0050: string | null;
    not_this: string[];
    seen?: string[];
    after?: { text: string; study?: string };
    period?: string;
    charts?: Chart[];
}
export interface OverviewMethod {
    id: string;
    name: string;
    summary: string;
    vs_0050: string | null;
}
export interface Overview {
    /** One sentence on where all studies stand together. */
    headline?: string;
    methods: OverviewMethod[];
    studies: OverviewStudy[];
}

export async function readOverview(
    signal: AbortSignal,
    fetcher: typeof fetch = fetch,
): Promise<Overview> {
    const response = await fetcher("/history-api/research-overview", {
        signal,
        headers: {
            "X-Research-Data-Mode": artifactMode(
                import.meta.env?.VITE_ARTIFACT_MODE,
            ),
        },
    });
    if (
        !response.ok ||
        response.headers.get("content-type")?.includes("text/html")
    )
        throw new Error("研究總覽暫時讀不到，資料服務可能還沒啟動。");
    const value = (await response.json()) as Partial<Overview>;
    if (!Array.isArray(value?.methods) || !Array.isArray(value?.studies))
        throw new Error("研究總覽的格式不對，無法讀取。");
    return {
        headline: value.headline,
        methods: value.methods,
        studies: value.studies,
    };
}

export const UNSORTED: OverviewMethod = {
    id: "unsorted",
    name: "還沒整理",
    summary: "有研究紀錄，但還沒寫白話答案。先顯示原本的文字。",
    vs_0050: null,
};

/** Adds studies that have a card but no overview entry, so none goes missing. */
export function withUnlisted(
    overview: Overview,
    cards: readonly {
        id: string;
        question: string;
        answer: string;
        limitation: string | null;
    }[],
): Overview {
    const listed = new Set(overview.studies.map((study) => study.id));
    const extra = cards
        .filter((card) => /^\d{8}-/.test(card.id) && !listed.has(card.id))
        .map((card): OverviewStudy => ({
            id: card.id,
            method: UNSORTED.id,
            question: card.question,
            answer: card.answer,
            result: null,
            vs_0050: null,
            not_this: card.limitation ? [card.limitation] : [],
        }));
    if (!extra.length) return overview;
    return {
        ...overview,
        methods: [UNSORTED, ...overview.methods],
        studies: [...extra, ...overview.studies],
    };
}

/** A task without a readable card or checked reading arrives as a placeholder. */
export const isReadable = (card: {
    sourceVerdict?: string;
    reading?: { edition?: unknown };
}) => !!card.sourceVerdict || !!card.reading?.edition;

/** What the page cannot vouch for when the study cards were not all read. */
export function recordsGap(
    overview: Overview,
    studies: {
        cards:
            | readonly ({ id: string } & Parameters<typeof isReadable>[0])[]
            | null;
        loading: boolean;
        stale: boolean;
        fallback: boolean;
    },
): { text: string; kind: "unchecked" | "reading" | "no_card" } | null {
    if (studies.fallback || studies.stale)
        return {
            text: "這裡是總覽已整理的題目；新增的紀錄暫時無法核對。",
            kind: "unchecked",
        };
    if (studies.loading)
        return { text: "正在核對有沒有新的紀錄。", kind: "reading" };
    const listed = new Set(overview.studies.map((study) => study.id));
    const noCard = (studies.cards ?? []).filter(
        (card) =>
            /^\d{8}-/.test(card.id) &&
            !isReadable(card) &&
            !listed.has(card.id),
    ).length;
    return noCard
        ? {
              text: `另有 ${noCard} 個任務還沒有可讀的研究卡片，多半還在規劃，沒有列在這裡。`,
              kind: "no_card",
          }
        : null;
}

export interface Filter {
    result: Result | null;
    query: string;
    by: "method" | "month";
}
export interface Group {
    id: string;
    name: string;
    method: OverviewMethod | null;
    studies: OverviewStudy[];
}

/** Newest first inside each group; empty groups are left out. */
export function groups(overview: Overview, filter: Filter): Group[] {
    const names = new Map(overview.methods.map((m) => [m.id, m.name]));
    const query = filter.query.trim().toLowerCase();
    const shown = overview.studies
        .filter(
            (study) =>
                (!filter.result || study.result === filter.result) &&
                (!query ||
                    `${study.question}${study.answer}${names.get(study.method) ?? ""}${study.id}`
                        .toLowerCase()
                        .includes(query)),
        )
        .sort((a, b) => b.id.slice(0, 8).localeCompare(a.id.slice(0, 8)));
    const all: Group[] =
        filter.by === "method"
            ? overview.methods.map((method) => ({
                  id: method.id,
                  name: method.name,
                  method,
                  studies: shown.filter((s) => s.method === method.id),
              }))
            : [...new Set(shown.map((s) => s.id.slice(0, 6)))].map((month) => ({
                  id: month,
                  name: `${month.slice(0, 4)} 年 ${Number(month.slice(4))} 月`,
                  method: null,
                  studies: shown.filter((s) => s.id.startsWith(month)),
              }));
    return all.filter((group) => group.studies.length);
}

export const studyDate = (id: string) =>
    `${id.slice(0, 4)}/${id.slice(4, 6)}/${id.slice(6, 8)}`;

export const resultText = (result: Result | null) => result ?? UNSORTED.name;

/** Position and width in percent; the right side keeps room for the number. */
export function barLayout(rows: readonly { value: number }[]) {
    const low = Math.min(0, ...rows.map((row) => row.value));
    const high = Math.max(0, ...rows.map((row) => row.value));
    const span = ((high - low) * 100) / 66 || 1;
    const at = (value: number) => ((value - low) / span) * 100;
    return { at, zero: at(0), negative: low < 0 };
}

export const signedNumber = (value: number, digits?: number) =>
    `${value > 0 ? "+" : value < 0 ? "−" : ""}${digits === undefined ? Math.abs(value).toLocaleString("en-US") : Math.abs(value).toFixed(digits)}`;

import { resultText, type Result } from "./model";

const LOOK: Record<Result, { tone: string; path: string }> = {
    有線索: { tone: "clue", path: "M5 12l4 4 10-10" },
    沒過關: { tone: "fail", path: "M6 6l12 12M18 6L6 18" },
    分不出來: {
        tone: "open",
        path: "M9 9a3 3 0 1 1 4 2.8c-.8.4-1 .9-1 1.7M12 18v.01",
    },
    結果不一致: {
        tone: "open",
        path: "M7 4v16M7 4L4 7M7 4l3 3M17 20V4M17 20l-3-3M17 20l3-3",
    },
    只描述: { tone: "plain", path: "M5 7h14M5 12h14M5 17h9" },
    還沒有答案: {
        tone: "plain",
        path: "M12 7v5l3 2M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18",
    },
    找不到報告: { tone: "plain", path: "M6 4h8l4 4v12H6zM9 12h6" },
};
const UNSORTED = { tone: "plain", path: "M6 12h.01M12 12h.01M18 12h.01" };

export function ResultIcon({ result }: { result: Result | null }) {
    const { tone, path } = result ? LOOK[result] : UNSORTED;
    return (
        <svg
            className={`ov-icon ov-${tone}`}
            viewBox="0 0 24 24"
            aria-hidden="true"
        >
            <path d={path} />
        </svg>
    );
}

export function ResultTag({ result }: { result: Result | null }) {
    const { tone } = result ? LOOK[result] : UNSORTED;
    return (
        <span className={`ov-tag ov-${tone}`}>
            <ResultIcon result={result} />
            {resultText(result)}
        </span>
    );
}

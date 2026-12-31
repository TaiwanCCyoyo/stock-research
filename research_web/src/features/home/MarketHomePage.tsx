import { useEffect, useState } from "react";
import { readHistoryWhenReady, type HistoryStatus } from "../full-history/api";
import {
    HISTORY_SCHEMA,
    type HistoryFrame,
    type HistoryMetadata,
} from "../full-history/types";
import { latestMarketSummary } from "./model";
import { MarketOverview } from "./HomeView";
import { ProgressLine, SkeletonCards } from "../../components/ui/primitives";
import "./home.css";

const DOORS = [
    ["#overview/stocks", "找一檔股票", "價格、均線、法人買賣和月營收"],
    ["#market", "飆股地圖", "拖時間，看過去哪些族群一起大漲"],
    ["#funds", "ETF 圖鑑", "ETF 怎麼選股、持有什麼"],
    ["#overview", "資料更新了沒", "每份資料到哪一天，有沒有缺"],
] as const;

function useLatestMarket() {
    const [frame, setFrame] = useState<HistoryFrame | null>(null),
        [error, setError] = useState(""),
        [startup, setStartup] = useState<HistoryStatus | null>(null),
        [retryCount, setRetryCount] = useState(0);
    useEffect(() => {
        const controller = new AbortController();
        setError("");
        setStartup(null);
        const onStatus = (status: HistoryStatus) => {
            if (!controller.signal.aborted) setStartup(status);
        };
        readHistoryWhenReady<HistoryMetadata>(
            "/metadata",
            controller.signal,
            onStatus,
        )
            .then((metadata) => {
                const latest = metadata.dates.at(-1);
                if (metadata.schema !== HISTORY_SCHEMA || !latest)
                    throw new Error("歷史資料尚未提供最新日期。");
                return readHistoryWhenReady<HistoryFrame>(
                    `/frame?date=${encodeURIComponent(latest)}`,
                    controller.signal,
                    onStatus,
                ).then((value) => {
                    if (
                        value.schema !== HISTORY_SCHEMA ||
                        value.catalogId !== metadata.catalogId ||
                        value.date !== latest
                    )
                        throw new Error("這一頁與地圖的資料版本尚未一致。");
                    if (!controller.signal.aborted) setFrame(value);
                });
            })
            .catch((cause) => {
                if (!controller.signal.aborted)
                    setError(
                        cause instanceof Error
                            ? cause.message
                            : "市場資料無法讀取。",
                    );
            });
        return () => controller.abort();
    }, [retryCount]);
    return {
        frame,
        error,
        startup,
        retry: () => setRetryCount((value) => value + 1),
    };
}

/** Market data entry: the latest map summary and the tools for looking things up. */
export function MarketHomePage() {
    const market = useLatestMarket();
    const summary = market.frame ? latestMarketSummary(market.frame) : null;
    const date = market.frame?.date;
    return (
        <div className="u-page hm-page">
            <div className="u-eyebrow">
                歷史回看{date ? ` · 截至 ${date.replaceAll("-", "/")}` : ""}
            </div>
            <h1 className="u-title">看市場</h1>
            <p className="u-lede">
                回看歷史辨識的波段，不是當時已知的選股訊號。
                這裡列出已出現起漲候選、尚未確認結束且漲幅指標達 100% 的股票；
                滿一年採年化，未滿一年採實際漲幅。
            </p>
            {summary && date ? (
                <MarketOverview summary={summary} date={date} />
            ) : market.error ? (
                <div className="u-card hm-state" role="alert">
                    <p>市場資料暫時讀不到。</p>
                    <button
                        className="u-btn u-btn-primary"
                        onClick={market.retry}
                    >
                        重新讀取
                    </button>
                </div>
            ) : (
                <div className="hm-loading">
                    {market.startup?.state === "loading" &&
                        market.startup.total > 0 && (
                            <ProgressLine
                                label="市場資料準備中"
                                done={market.startup.completed}
                                total={market.startup.total}
                            />
                        )}
                    <SkeletonCards
                        count={2}
                        className="u-grid-2"
                        label="正在讀取市場資料"
                    />
                </div>
            )}
            <h2 className="u-section-title">查資料</h2>
            <div className="hm-doors">
                {DOORS.map(([href, title, text]) => (
                    <a className="u-card" href={href} key={href}>
                        <b>{title}</b>
                        <span className="u-muted">{text}</span>
                    </a>
                ))}
            </div>
        </div>
    );
}

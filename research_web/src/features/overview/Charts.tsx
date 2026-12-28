import {
    barLayout,
    signedNumber,
    type BarChart,
    type Chart,
    type RangeChart,
} from "./model";

function Bars({ chart }: { chart: BarChart }) {
    const { at, zero, negative } = barLayout(chart.rows);
    return (
        <>
            {chart.rows.map((row) => {
                const end = at(row.value);
                const number = chart.signed
                    ? signedNumber(row.value)
                    : row.value.toLocaleString("en-US");
                return (
                    <div className="ov-bar" key={row.label}>
                        <span>{row.label}</span>
                        <div className="ov-track">
                            <i
                                className={
                                    (row.baseline ? "is-base " : "") +
                                    (row.value < 0 ? "is-negative" : "")
                                }
                                style={{
                                    left: `${Math.min(zero, end)}%`,
                                    width: `${Math.abs(end - zero)}%`,
                                }}
                            />
                            {negative && (
                                <span
                                    className="ov-zero"
                                    style={{ left: `${zero}%` }}
                                />
                            )}
                            <b style={{ left: `${Math.max(zero, end)}%` }}>
                                {number}
                                {chart.unit === "%" ? "%" : ` ${chart.unit}`}
                            </b>
                        </div>
                    </div>
                );
            })}
        </>
    );
}

function Ranges({ chart }: { chart: RangeChart }) {
    const values = chart.rows.flatMap((row) => [row.low, row.high]);
    const low = Math.min(0, ...values);
    const high = Math.max(chart.useful, ...values);
    const pad = (high - low) * 0.12;
    const at = (value: number) =>
        `${((value - low + pad) / (high - low + pad * 2)) * 100}%`;
    return (
        <>
            {chart.rows.map((row) => (
                <div className="ov-bar ov-range" key={row.label}>
                    <span>{row.label}</span>
                    <div className="ov-track">
                        <span className="ov-zero" style={{ left: at(0) }} />
                        <span
                            className="ov-useful"
                            style={{ left: at(chart.useful) }}
                        />
                        <i
                            style={{
                                left: at(row.low),
                                right: `calc(100% - ${at(row.high)})`,
                            }}
                        />
                        <u style={{ left: at(row.value) }} />
                        <b style={{ left: at(row.value) }}>
                            {signedNumber(row.value, 1)}
                        </b>
                    </div>
                </div>
            ))}
            <div className="ov-bar ov-scale" aria-hidden="true">
                <span />
                <div>
                    <span style={{ left: at(0) }}>沒差別</span>
                    <span style={{ left: at(chart.useful) }}>門檻</span>
                </div>
            </div>
            <p className="u-muted">
                橫線是把碰巧算進去之後，可能的範圍。虛線是事前訂的「有意義的差距」，多{" "}
                {chart.useful} {chart.unit}；超過了也不代表可以照著買。
            </p>
        </>
    );
}

export function StudyChart({ chart }: { chart: Chart }) {
    return (
        <figure className="ov-chart">
            <figcaption>{chart.title}</figcaption>
            {chart.kind === "bars" ? (
                <Bars chart={chart} />
            ) : (
                <Ranges chart={chart} />
            )}
        </figure>
    );
}

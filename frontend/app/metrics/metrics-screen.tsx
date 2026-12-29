"use client";

import { count, formatDay, money, percent } from "@/lib/text";
import type { Measurement, Metrics, SearchMethod } from "@/lib/types";
import { useApi } from "@/lib/use-api";

import { Failure } from "../failure";

export function MetricsScreen() {
  const { data, error, reload } = useApi<Metrics>("/metrics");
  return (
    <div className="page">
      <header className="head">
        <h1>Metrics</h1>
        {data && (
          <p className="lead">
            You have {count(data.documents, "document")} with {count(data.versions, "version")} and{" "}
            {count(data.requirements, "requirement")} in the current versions.
          </p>
        )}
      </header>
      {error ? (
        <Failure message={error} retry={reload} />
      ) : !data ? (
        <p role="status">Loading metrics…</p>
      ) : (
        <>
          <QualitySection quality={data.quality} />
          <ActivitySection metrics={data} />
          <UsageSection metrics={data} />
        </>
      )}
    </div>
  );
}

function QualitySection({ quality }: { quality: Metrics["quality"] }) {
  return (
    <section aria-labelledby="quality" className="block">
      <h2 id="quality">How often is SpecDiff right?</h2>
      <p className="notice">{quality.limits}</p>
      <ul className="legend" aria-label="Colors">
        <li>
          <span className="swatch baseline" aria-hidden="true" />
          Simpler method, for comparison
        </li>
        <li>
          <span className="swatch rules" aria-hidden="true" />
          SpecDiff
        </li>
        <li>
          <span className="swatch ai" aria-hidden="true" />
          SpecDiff with AI, last measured {formatDay(quality.model_measured_on)}
        </li>
        <li>
          <span className="swatch target" aria-hidden="true" />
          Target
        </li>
      </ul>
      <div className="measurements">
        {quality.measurements.map((item) => (
          <MeasurementTable key={item.id} item={item} />
        ))}
      </div>
      <SearchTable search={quality.search_methods} />
      <h3>Not measured yet</h3>
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Question</th>
            <th scope="col">Target</th>
            <th scope="col">Why there is no result</th>
          </tr>
        </thead>
        <tbody>
          {quality.not_measured.map((item) => (
            <tr key={item.title}>
              <th scope="row">{item.title}</th>
              <td data-label="Target">{item.target}</td>
              <td data-label="Reason">{item.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function SearchTable({ search }: { search: Metrics["quality"]["search_methods"] }) {
  const columns = [
    ["In the first 5", (item) => percent(item.found_5)],
    ["In the first 10", (item) => percent(item.found_10)],
    ["In the first 20", (item) => percent(item.found_20)],
    ["Right among 10", (item) => percent(item.useful)],
    ["First right one", (item) => item.first_right.toFixed(2)],
    ["Time", (item) => seconds(item.milliseconds, 2)],
    ["Cost", (item) => (item.highest_dollars ? `Below ${money(item.highest_dollars)}` : "None")],
  ] satisfies [string, (item: SearchMethod) => string][];
  return (
    <>
      <h3 id="search-methods">Ways to search for affected places, side by side</h3>
      <p className="quiet">
        Tested on {search.cases}. The first three columns say how many affected places were found. “Right among
        10” is the share of the first 10 results that are affected. “First right one” is 1 if the first result is always right, and
        0.5 if it is usually the second. Time and cost are for one change.
      </p>
      <table className="table methods" aria-labelledby="search-methods">
        <thead>
          <tr>
            <th scope="col">Method</th>
            {columns.map(([name]) => (
              <th key={name} scope="col" className="numeric">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {search.methods.map((item) => (
            <tr key={item.system}>
              <th scope="row">
                <span className={`swatch ${item.role}`} aria-hidden="true" /> {item.system}
              </th>
              {columns.map(([name, show]) => (
                <td key={name} data-label={name} className="numeric">
                  {show(item)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="quiet">{search.note}</p>
    </>
  );
}

function MeasurementTable({ item }: { item: Measurement }) {
  return (
    <figure className="measurement">
      <figcaption>
        <h3>{item.title}</h3>
        <p className="quiet">
          {item.measure}. Tested on {item.cases}.{" "}
          {item.target === null ? "No target is set." : `Target: ${item.target < 1 ? "at least " : ""}${percent(item.target)}.`}
        </p>
      </figcaption>
      <table>
        <thead className="hidden">
          <tr>
            <th scope="col">Method</th>
            <th scope="col">Result</th>
            <th scope="col">Details</th>
          </tr>
        </thead>
        <tbody>
          {item.results.map((result) => (
            <tr key={result.system} className={result.role}>
              <th scope="row">{result.system}</th>
              <td>
                <span className="track" aria-hidden="true">
                  <span className={`fill ${result.role}`} style={{ width: `${100 * result.value}%` }} />
                  {item.target !== null && (
                    <span className="target" style={{ left: `${100 * item.target}%` }} />
                  )}
                </span>
                <strong>{percent(result.value)}</strong>
              </td>
              <td className="quiet">
                {result.counts}
                {result.mistakes && `. ${result.mistakes}`}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {item.note && <p className="quiet">{item.note}</p>}
    </figure>
  );
}

const seconds = (milliseconds: number | null, digits = 1) =>
  milliseconds === null ? "Unknown" : `${(milliseconds / 1000).toFixed(digits)} s`;

function ActivitySection({ metrics }: { metrics: Metrics }) {
  const { activity, agreement, jobs } = metrics;
  const open = jobs.waiting + jobs.running;
  const places = activity.needs_work + activity.not_affected;
  const files = activity.related + activity.not_related;
  const facts: [string, number, string][] = [
    ["Places decided", places, `${activity.needs_work.toLocaleString("en")} marked “Needs work”`],
    ["Files decided", files, `${activity.related.toLocaleString("en")} marked “Related”`],
    ["Issues approved", activity.issues_approved, `${activity.issues_created.toLocaleString("en")} created on GitHub`],
    [
      "Background jobs done",
      jobs.succeeded,
      `${jobs.repeated.toLocaleString("en")} after a second try, ${jobs.failed.toLocaleString("en")} failed`,
    ],
  ];
  return (
    <section aria-labelledby="activity" className="block">
      <h2 id="activity">What happened in your library?</h2>
      <dl className="facts">
        {facts.map(([name, number, more]) => (
          <div key={name}>
            <dt>{name}</dt>
            <dd>
              <strong>{number.toLocaleString("en")}</strong>
              {number + jobs.failed > 0 && <span className="quiet">{more}</span>}
            </dd>
          </div>
        ))}
      </dl>
      {agreement.decided > 0 && (
        <p>
          After the AI gave its opinion, you decided about {count(agreement.decided, "place")} and agreed with it in{" "}
          {agreement.agreed.toLocaleString("en")}.
        </p>
      )}
      {open > 0 && (
        <p>
          In the background, {count(open, "job")} {open === 1 ? "is" : "are"} open now
          {jobs.oldest_seconds !== null && jobs.oldest_seconds >= 60 && (
            <>, and the oldest waits for {count(Math.floor(jobs.oldest_seconds / 60), "minute")}</>
          )}
          .
        </p>
      )}
    </section>
  );
}

function UsageSection({ metrics }: { metrics: Metrics }) {
  const { model, search_model: search, check_model: checker, usage } = metrics;
  const spent = Number(metrics.spent_this_month_usd);
  const limit = metrics.monthly_limit_usd ? Number(metrics.monthly_limit_usd) : null;
  const speed = metrics.quality.model_speed;
  return (
    <section aria-labelledby="usage" className="block">
      <h2 id="usage">What does the AI cost?</h2>
      <p>
        {!model
          ? search || checker
            ? "No model is asked about changes."
            : "No model is set up, so SpecDiff uses only rules and costs nothing."
          : model.provider === "simulated"
            ? "Test mode is on for “Ask AI”: answers are made up, and nothing is sent or paid."
            : `SpecDiff asks ${model.model} only when you press “Ask AI”.`}{" "}
        {search &&
          (search.provider === "simulated"
            ? "Search by meaning is in test mode: it only counts words."
            : `“Find affected code” also searches by meaning with ${search.model}, ${
                search.is_local ? "which runs on this computer and is free." : "which costs money for each new search."
              }`)}{" "}
        {checker &&
          (checker.is_local
            ? "Test mode is on for “Ask AI” beside a file: answers are made up."
            : `“Ask AI” beside a file asks ${checker.model} about that one part of the file.`)}
      </p>
      {limit !== null && (
        <div className="spending">
          <p>
            <strong>{money(spent)}</strong> of {money(limit)} spent this month
          </p>
          <span className="track" aria-hidden="true">
            <span className="fill ai" style={{ width: `${Math.min(100, (100 * spent) / limit)}%` }} />
          </span>
        </div>
      )}
      {usage.length === 0 ? (
        <p className="empty">No model has been asked yet.</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th scope="col">Model</th>
              <th scope="col" className="numeric">
                Calls
              </th>
              <th scope="col" className="numeric">
                Usable answers
              </th>
              <th scope="col" className="numeric">
                Could not tell
              </th>
              <th scope="col" className="numeric">
                Tokens in and out
              </th>
              <th scope="col" className="numeric">
                Usual time
              </th>
              <th scope="col" className="numeric">
                Longest
              </th>
              <th scope="col" className="numeric">
                Cost
              </th>
            </tr>
          </thead>
          <tbody>
            {usage.map((item) => (
              <tr key={`${item.provider} ${item.model}`}>
                <th scope="row">{item.provider === "simulated" ? `Test mode (${item.model})` : item.model}</th>
                <td data-label="Calls" className="numeric">
                  {item.calls.toLocaleString("en")}
                </td>
                <td data-label="Usable answers" className="numeric">
                  {item.answered.toLocaleString("en")}
                </td>
                <td data-label="Could not tell" className="numeric">
                  {item.unsure.toLocaleString("en")}
                </td>
                <td data-label="Tokens in and out" className="numeric">
                  {item.input_tokens.toLocaleString("en")} and {item.output_tokens.toLocaleString("en")}
                </td>
                <td data-label="Usual time" className="numeric">
                  {seconds(item.median_ms)}
                </td>
                <td data-label="Longest" className="numeric">
                  {seconds(item.slowest_ms)}
                </td>
                <td data-label="Cost" className="numeric">
                  {money(item.cost_usd)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="quiet">
        Costs are worked out from tokens and list prices, not from an invoice. In the tests above,{" "}
        {count(speed.calls, "call")} to {speed.model} cost {money(speed.dollars_per_call)} each on average, and
        the usual time was {speed.median_seconds.toFixed(1)} s.
      </p>
    </section>
  );
}

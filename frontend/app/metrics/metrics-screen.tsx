"use client";

import { count, formatDay, money, percent } from "@/lib/text";
import type { Measurement, Metrics } from "@/lib/types";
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

const seconds = (milliseconds: number | null) =>
  milliseconds === null ? "Unknown" : `${(milliseconds / 1000).toFixed(1)} s`;

function UsageSection({ metrics }: { metrics: Metrics }) {
  const { model, search_model: search, check_model: checker, usage, jobs } = metrics;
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
      {metrics.agreement.decided > 0 && (
        <p>
          After the AI gave its opinion, you decided about {count(metrics.agreement.decided, "place")} and agreed with
          it in {metrics.agreement.agreed.toLocaleString("en")}.
        </p>
      )}
      {jobs.waiting + jobs.running + jobs.failed > 0 && (
        <p>
          In the background, {count(jobs.waiting + jobs.running, "question")}{" "}
          {jobs.waiting + jobs.running === 1 ? "is" : "are"} open now
          {jobs.oldest_seconds !== null && jobs.oldest_seconds >= 60 && (
            <>, and the oldest waits for {count(Math.floor(jobs.oldest_seconds / 60), "minute")}</>
          )}
          . {count(jobs.failed, "question")} got no answer so far.
        </p>
      )}
      <p className="quiet">
        Costs are worked out from tokens and list prices, not from an invoice. In the tests above,{" "}
        {count(speed.calls, "call")} to {speed.model} cost {money(speed.dollars_per_call)} each on average, and
        the usual time was {speed.median_seconds.toFixed(1)} s.
      </p>
    </section>
  );
}

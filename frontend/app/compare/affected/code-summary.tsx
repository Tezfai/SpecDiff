import { count, visible } from "@/lib/text";
import type { ModelInUse, Repository } from "@/lib/types";

import { Failure } from "../../failure";

/** Says which code is searched, or how to add some. */
export function CodeSummary(props: {
  repositories: Repository[] | undefined;
  model: ModelInUse | null;
  checker: ModelInUse | null;
  error: string | undefined;
  retry: () => void;
  chosen: Repository | null;
  onChoose: (id: string) => void;
}) {
  const { repositories, model, checker, chosen } = props;
  if (props.error) return <Failure message={props.error} retry={props.retry} />;
  if (!repositories) return null;
  if (!chosen) {
    return (
      <div className="notice">
        <p>
          SpecDiff can also look for code, tests and documents that a change may affect. Add a Git repository
          once, from the SpecDiff folder:
        </p>
        <p>
          <code className="command">python -m uv run --project backend python scripts/add_repository.py FOLDER</code>
        </p>
      </div>
    );
  }
  return (
    <div className="notice code-choice">
      {repositories.length > 1 ? (
        <label>
          Code to search
          <select value={chosen.id} onChange={(event) => props.onChoose(event.target.value)}>
            {repositories.map((item) => (
              <option key={item.id} value={item.id}>
                {visible(item.name)}
              </option>
            ))}
          </select>
        </label>
      ) : (
        <p>
          Code to search: <strong>{visible(chosen.name)}</strong>
        </p>
      )}
      <p className="quiet">
        Commit {chosen.commit_sha.slice(0, 10)}, {count(chosen.file_count, "file")}
        {chosen.skipped_count > 0 && `, ${chosen.skipped_count.toLocaleString("en")} more could not be read as text`}.
        Newer commits are searched after you add them.
      </p>
      {model && !model.is_local && (
        <p className="quiet">
          “Find affected code” sends the words of that change to {model.provider} ({model.model}).
        </p>
      )}
      {checker && (
        <p className="quiet">
          {checker.is_local
            ? "Test mode: “Ask AI” beside a file gives a made-up answer and sends nothing."
            : `“Ask AI” beside a file sends the change and up to 40 lines of that file to ${checker.provider} (${checker.model}). This costs money.`}
        </p>
      )}
    </div>
  );
}

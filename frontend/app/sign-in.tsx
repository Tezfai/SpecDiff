"use client";

const PROBLEMS: Record<string, string> = {
  not_invited: "You are not invited to this SpecDiff yet. Ask an admin to add your GitHub name.",
  expired: "That took too long, or it began in another window. Try again.",
  cancelled: "You did not sign in, because GitHub was not allowed to say who you are.",
  github: "GitHub could not confirm who you are. Try again in a moment.",
};

/** Shown instead of every page until someone signs in. Afterwards that page opens. */
export function SignIn() {
  // Only shown after the server was asked, so there is always a window.
  const query = new URLSearchParams(window.location.search);
  const problem = PROBLEMS[query.get("problem") ?? ""];
  query.delete("problem");
  const page = window.location.pathname + (query.size > 0 ? `?${query}` : "");
  return (
    <div className="page">
      <header className="head">
        <h1>Sign in</h1>
        <p className="lead">This SpecDiff is for invited people. GitHub tells it who you are.</p>
      </header>
      {problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
      <p>
        <a className="button primary" href={`/api/sign-in?${new URLSearchParams({ to: page })}`}>
          Sign in with GitHub
        </a>
      </p>
      <p className="quiet">SpecDiff gets your GitHub name and number, and no access to your repositories.</p>
    </div>
  );
}

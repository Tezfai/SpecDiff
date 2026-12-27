"use client";

import { type FormEvent, useRef, useState } from "react";

import { invite, setRole } from "@/lib/api";
import { formatDay, visible } from "@/lib/text";
import type { Member, Role } from "@/lib/types";
import { useAction } from "@/lib/use-action";
import { useApi } from "@/lib/use-api";

import { Failure } from "../failure";
import { useMe } from "../session";

const ROLES: Record<Role, { name: string; may: string }> = {
  viewer: { name: "Viewer", may: "sees everything and changes nothing" },
  reviewer: { name: "Reviewer", may: "also uploads files, asks AI and decides" },
  admin: { name: "Admin", may: "also invites and removes people" },
};

export function PeopleScreen() {
  const me = useMe();
  if (me?.name && me.role === "admin") return <People me={me.id} />;
  return (
    <div className="page">
      <h1>People</h1>
      <p>{me?.name ? "Only an admin can see this page." : "Sign-in is not set up, so there are no people here."}</p>
    </div>
  );
}

function People({ me }: { me: string | null }) {
  const { data, error, reload } = useApi<Member[]>("/people", { keep: true });
  const [newer, setNewer] = useState<Member[] | null>(null);
  const [message, setMessage] = useState("");
  const status = useRef<HTMLParagraphElement>(null);
  const { busy, problem, run } = useAction();
  const people = newer ?? data;

  const change = (person: Member, role: Role | null) =>
    run(async () => {
      setMessage("");
      const answer = await setRole(person.id, role);
      if (person.id === me) {
        // Other rights now, so nothing that was loaded may stay.
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.assign("/");
        return;
      }
      setNewer(answer);
      setMessage(`${visible(person.name)} ${role ? `is ${ROLES[role].name.toLowerCase()} now` : "was removed"}.`);
      if (!role) status.current?.focus(); // The pressed button is gone.
    });

  return (
    <div className="page">
      <header className="head">
        <h1>People</h1>
        <p className="lead">Who may use this SpecDiff. Everyone signs in with GitHub.</p>
      </header>
      <Invite onInvited={setNewer} />
      <section aria-labelledby="members" className="block">
        <h2 id="members">Members</h2>
        <p role="status" ref={status} tabIndex={-1} className={message ? undefined : "hidden"}>
          {message}
        </p>
        {problem && (
          <p className="notice error" role="alert">
            {problem}
          </p>
        )}
        {error ? (
          <Failure message={error} retry={reload} />
        ) : !people ? (
          <p role="status">Loading people…</p>
        ) : (
          <table className="table people">
            <thead>
              <tr>
                <th scope="col">GitHub name</th>
                <th scope="col">Role</th>
                <th scope="col">Added</th>
                <th scope="col">
                  <span className="hidden">Remove</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {people.map((person) => (
                <tr key={person.id}>
                  <th scope="row">
                    {visible(person.name)}
                    {person.id === me && <span className="quiet">You</span>}
                  </th>
                  <td>
                    <RoleChoice
                      label={`Role of ${visible(person.name)}`}
                      value={person.role}
                      onChange={(role) => void change(person, role)}
                    />
                  </td>
                  <td data-label="Added">{formatDay(person.since)}</td>
                  <td>
                    <button
                      type="button"
                      className="small"
                      aria-disabled={busy}
                      aria-label={`Remove ${visible(person.name)}`}
                      onClick={() => void change(person, null)}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="quiet">
          {Object.values(ROLES)
            .map((role) => `${role.name}: ${role.may}.`)
            .join(" ")}{" "}
          Decisions of removed people stay, with their name.
        </p>
      </section>
    </div>
  );
}

function RoleChoice(props: { label: string; value: Role; onChange: (role: Role) => void }) {
  return (
    <select
      aria-label={props.label}
      value={props.value}
      onChange={(event) => props.onChange(event.target.value as Role)}
    >
      {(Object.keys(ROLES) as Role[]).map((role) => (
        <option key={role} value={role}>
          {ROLES[role].name}
        </option>
      ))}
    </select>
  );
}

function Invite({ onInvited }: { onInvited: (people: Member[]) => void }) {
  const [name, setName] = useState("");
  const [role, setNewRole] = useState<Role>("reviewer");
  const field = useRef<HTMLInputElement>(null);
  const { busy, problem, run } = useAction();

  async function add(event: FormEvent) {
    event.preventDefault();
    const isAdded = await run(async () => onInvited(await invite(name, role)));
    if (isAdded) setName("");
    field.current?.focus();
  }

  return (
    <div className="block">
      <form className="one-field" onSubmit={(event) => void add(event)}>
        <label>
          GitHub name
          <input
            ref={field}
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
            maxLength={100}
            pattern="\s*[A-Za-z0-9_\-]+\s*"
            title="Letters, digits, hyphens and underscores"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
          />
        </label>
        <RoleChoice label="Role of the new person" value={role} onChange={setNewRole} />
        <button type="submit" className="primary" aria-disabled={busy}>
          {busy ? "Asking GitHub…" : "Add person"}
        </button>
      </form>
      <p className="quiet">SpecDiff sends no message. Tell them that they can sign in now.</p>
      {problem && (
        <p className="notice error" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}

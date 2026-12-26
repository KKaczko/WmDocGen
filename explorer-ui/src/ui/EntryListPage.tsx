import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";

import type { SearchEntry } from "../contract";
import { useExplorer } from "../data/explorer-context";
import { DESCRIPTION_LABEL, entryPath } from "./labels";
import { SectionHeading } from "./SectionHeading";

/** Every trigger and exposed service: where work reaches the server. */
export function EntryListPage() {
  const { search } = useExplorer();
  const [text, setText] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const shown = useMemo(() => {
    const needle = text.trim().toLowerCase();
    return search.entries.filter((item) =>
      `${item.name} ${item.label} ${item.kind} ${item.package}`.toLowerCase().includes(needle),
    );
  }, [search.entries, text]);

  useEffect(() => {
    document.title = "Entry points · WmDocGen Explorer";
    heading.current?.focus();
  }, []);

  return (
    <article className="service" aria-labelledby="entries-title">
      <header className="service-header">
        <h1 id="entries-title" ref={heading} tabIndex={-1}>
          Entry points
        </h1>
        <p className="note">
          Triggers, REST and SOAP endpoints and other artifacts that name a service, declared
          process starts, and services the documentation owner declares as entry points. A
          descriptor may also name services for outgoing calls.
        </p>
      </header>
      <section className="section" aria-labelledby="entries-list-title">
        <SectionHeading id="entries-list-title" source="analysis">
          Where work arrives
        </SectionHeading>
        <div className="graph-controls">
          <label htmlFor="entries-filter">
            Filter{" "}
            <input
              id="entries-filter"
              type="search"
              value={text}
              placeholder="name, queue, path or package"
              onChange={(event) => setText(event.target.value)}
            />
          </label>
          <span className="note" role="status">
            {shown.length} of {search.entries.length} shown
          </span>
        </div>
        <EntryTable entries={shown} withPackage />
      </section>
    </article>
  );
}

export function EntryTable({
  entries,
  withPackage = false,
}: {
  entries: readonly SearchEntry[];
  withPackage?: boolean;
}) {
  if (entries.length === 0) return <p className="muted">No entry point.</p>;
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th scope="col">Entry point</th>
            <th scope="col">Kind</th>
            <th scope="col">Listens to or exposed as</th>
            {withPackage ? <th scope="col">Package</th> : null}
            <th scope="col">Description</th>
          </tr>
        </thead>
        <tbody>
          {entries.map((item) => (
            <tr key={item.id}>
              <td>
                <Link to={entryPath(item.name)} className="service-link">
                  {item.name}
                </Link>
              </td>
              <td>{item.kind}</td>
              <td>{item.label}</td>
              {withPackage ? <td>{item.package}</td> : null}
              <td>
                {item.purpose ?? (
                  <span className="muted">{DESCRIPTION_LABEL[item.description]}</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

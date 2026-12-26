import { useEffect, useRef } from "react";
import { Link, useParams } from "react-router";

import type { SearchEntry } from "../contract";
import { useExplorer } from "../data/explorer-context";
import { NotFoundError } from "../data/repository";
import { useResource } from "../data/use-resource";
import type { LineNode } from "../domain/entry";
import { nestLines } from "../domain/entry";
import { DESCRIPTION_LABEL, packagePath } from "./labels";
import { OverviewSection } from "./OverviewSection";
import { RichText } from "./RichText";
import { SectionHeading } from "./SectionHeading";

/** One trigger or exposed service: what happens when work arrives there. */
export function EntryPage() {
  const { name = "" } = useParams();
  const { entriesByName } = useExplorer();
  const entry = entriesByName.get(name);
  if (entry === undefined) return <EntryNotInExport name={name} />;
  return <EntryView key={entry.id} entry={entry} />;
}

function EntryView({ entry }: { entry: SearchEntry }) {
  const { repository } = useExplorer();
  const resource = useResource(() => repository.entry(entry.id), entry.id);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    document.title = `${entry.name} · WmDocGen Explorer`;
  }, [entry.name]);
  useEffect(() => {
    if (resource.status === "ready") heading.current?.focus();
  }, [resource.status]);

  if (resource.status === "loading") {
    return (
      <p className="status-line" role="status">
        Loading {entry.name}…
      </p>
    );
  }
  if (resource.status === "error") {
    if (resource.error instanceof NotFoundError) return <EntryNotInExport name={entry.name} />;
    return (
      <p className="status-line error" role="alert">
        {resource.error.message}
      </p>
    );
  }
  const detail = resource.data;
  return (
    <article className="service" aria-labelledby="entry-point-title">
      <header className="service-header">
        <p className="eyebrow">Entry point</p>
        <h1 id="entry-point-title" ref={heading} tabIndex={-1}>
          {detail.name}
        </h1>
        <p>
          <RichText segments={detail.label} />
        </p>
        <ul className="badges" aria-label="Entry point facts">
          <li className="badge">{detail.kind}</li>
          <li className="badge">
            <Link to={packagePath(detail.package.name)}>{detail.package.name}</Link>
          </li>
          <li className={`badge description-${entry.description}`}>
            {DESCRIPTION_LABEL[entry.description]}
          </li>
        </ul>
      </header>
      <OverviewSection
        id="entry-description-title"
        title="What happens"
        description={detail.description}
        missing="No reviewed description for this entry point. The facts below come from static analysis."
      />
      <p className="note">
        The parts below are facts from the package files. Conditions are shown as written and never
        evaluated; open a service for the reasons and the assumptions behind them.
      </p>
      {detail.sections.map((section) => (
        <section
          key={section.key}
          className="section"
          aria-labelledby={`entry-section-${section.key}`}
        >
          <SectionHeading id={`entry-section-${section.key}`} source="analysis">
            {section.heading}
          </SectionHeading>
          <Lines nodes={nestLines(section.lines)} />
        </section>
      ))}
      <p>
        <Link to="/e">All entry points</Link>
      </p>
    </article>
  );
}

function Lines({ nodes }: { nodes: readonly LineNode[] }) {
  return (
    <ul className="fact-lines">
      {nodes.map((node, index) => (
        <li key={String(index)}>
          <RichText segments={node.line.text} />
          {node.children.length > 0 ? <Lines nodes={node.children} /> : null}
        </li>
      ))}
    </ul>
  );
}

function EntryNotInExport({ name }: { name: string }) {
  useEffect(() => {
    document.title = "Not in this export · WmDocGen Explorer";
  }, []);
  return (
    <section className="message-page">
      <h1>Not in this export</h1>
      <p>
        <code>{name}</code> is not a trigger or an exposed service in this explorer.
      </p>
      <p>
        <Link to="/e">All entry points</Link>
      </p>
    </section>
  );
}

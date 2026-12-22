import { useEffect, useMemo, useRef } from "react";
import { Link, useParams } from "react-router";

import type { SearchService, SearchTable, TableUse } from "../contract";
import { useExplorer } from "../data/explorer-context";
import { servicePath } from "./labels";
import { SectionHeading } from "./SectionHeading";

type Access = TableUse["access"];

const GROUPS: readonly { title: string; id: string; access: readonly Access[]; none: string }[] = [
  {
    title: "Written by",
    id: "table-writers",
    access: ["write", "read-write"],
    none: "No JDBC adapter service writes this table.",
  },
  {
    title: "Read by",
    id: "table-readers",
    access: ["read", "read-write"],
    none: "No JDBC adapter service reads this table.",
  },
];

/** One database table: which JDBC adapter services write it and which read it. */
export function TablePage() {
  const { name = "" } = useParams();
  const { search } = useExplorer();
  const table = search.tables.find((item) => item.name === name);
  return table === undefined ? (
    <TableNotInExport name={name} />
  ) : (
    <TableView key={name} table={table} />
  );
}

function TableView({ table }: { table: SearchTable }) {
  const { search } = useExplorer();
  const heading = useRef<HTMLHeadingElement>(null);
  const services = useMemo(
    () => new Map(search.services.map((item) => [item.id, item])),
    [search.services],
  );
  const users = (access: readonly Access[]) =>
    table.uses
      .filter((use) => access.includes(use.access))
      .map((use) => services.get(use.serviceId))
      .filter((item): item is SearchService => item !== undefined);
  const unknown = users(["unknown"]);

  useEffect(() => {
    document.title = `${table.name} · WmDocGen Explorer`;
    heading.current?.focus();
  }, [table.name]);

  return (
    <article className="service" aria-labelledby="table-title">
      <header className="service-header">
        <p className="eyebrow">Database table</p>
        <h1 id="table-title" ref={heading} tabIndex={-1}>
          {table.name}
        </h1>
        <p className="note">
          From the SQL of decoded JDBC adapter services and the tables configured for the others.
          Open a service to see who calls it. Tables that Java code or pub.db services use, and
          names built at run time, are not listed here.
        </p>
      </header>
      {GROUPS.map((group) => (
        <section key={group.id} className="section" aria-labelledby={group.id}>
          <SectionHeading id={group.id} source="adapter">
            {group.title}
          </SectionHeading>
          <Services services={users(group.access)} none={group.none} />
        </section>
      ))}
      {unknown.length > 0 ? (
        <section className="section" aria-labelledby="table-unknown">
          <SectionHeading id="table-unknown" source="adapter">
            Used, access not known
          </SectionHeading>
          <Services services={unknown} none="" />
        </section>
      ) : null}
    </article>
  );
}

function Services({ services, none }: { services: readonly SearchService[]; none: string }) {
  if (services.length === 0) return <p className="muted">{none}</p>;
  return (
    <ul className="link-list">
      {services.map((service) => (
        <li key={service.id}>
          <Link to={servicePath(service.name, service.package)} className="service-link">
            {service.name}
          </Link>{" "}
          <span className="muted">({service.package})</span>
          {service.purpose !== null ? <div className="muted small">{service.purpose}</div> : null}
        </li>
      ))}
    </ul>
  );
}

function TableNotInExport({ name }: { name: string }) {
  useEffect(() => {
    document.title = "Not in this export · WmDocGen Explorer";
  }, []);
  return (
    <section className="message-page">
      <h1>Not in this export</h1>
      <p>
        No JDBC adapter service in this explorer names the table <code>{name}</code>. A table may be
        listed with its schema: search for its name alone.
      </p>
      <p>
        <Link to="/">Back to the overview</Link>
      </p>
    </section>
  );
}

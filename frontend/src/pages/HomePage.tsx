import type { CSSProperties } from "react";
import { Link } from "react-router";

import { SystemCheck } from "../components/SystemCheck";
import { usePageTitle } from "../pageTitle";

const TEAM = [
  {
    role: "Product manager",
    color: "var(--role-pm)",
    duty: "Turns your idea into user stories and acceptance criteria, and asks you when something is unclear.",
  },
  {
    role: "Architect",
    color: "var(--role-architect)",
    duty: "Picks the tools, lays out the files and splits the work into tasks.",
  },
  {
    role: "Engineers",
    color: "var(--role-engineer)",
    duty: "Write the code, working on separate tasks at the same time.",
  },
  {
    role: "Tester",
    color: "var(--role-qa)",
    duty: "Writes tests from the acceptance criteria and runs them.",
  },
  {
    role: "Reviewer",
    color: "var(--role-reviewer)",
    duty: "Reads every change and sends back anything that misses the spec.",
  },
];

export function HomePage() {
  usePageTitle(null);
  return (
    <>
      <section className="intro intro-hero">
        <h1>Describe a program. A team of AI agents builds and tests it.</h1>
        <p className="lede">
          You approve the plan before any code is written, then watch each agent work. When the
          tests pass and the review is done, you get the finished project.
        </p>
        <Link to="/new" className="button-primary">
          Describe your program
        </Link>
      </section>

      <section aria-labelledby="team-title">
        <h2 id="team-title" className="section-title">
          Who works on your project, in order
        </h2>
        <ol className="team">
          {TEAM.map((member) => (
            <li key={member.role} className="team-member" style={{ "--role": member.color } as CSSProperties}>
              <span className="team-role">{member.role}</span>
              <span className="team-duty">{member.duty}</span>
            </li>
          ))}
        </ol>
      </section>

      <SystemCheck />
    </>
  );
}

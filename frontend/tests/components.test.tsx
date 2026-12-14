import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { EmptyState, ErrorState, PublicationBadge, SeverityBadge } from "@/components/ui";
import { FindingCard } from "@/features/findings/FindingCard";
import type { Finding } from "@/lib/types";

const finding: Finding = {
  id: "f1",
  filename: "src/users/search.py",
  line_start: 12,
  line_end: 14,
  severity: "critical",
  category: "security",
  title: "SQL injection via f-string query",
  explanation: "User input is interpolated into SQL.",
  evidence: "cursor.execute(f\"...\")",
  suggested_fix: "Use a parameterized query.",
  confidence: 96,
  status: "open",
  inline_status: "published_inline",
  inline_reason: null,
};

describe("finding rendering", () => {
  it("renders severity, file/line, evidence, fix, and inline status", () => {
    render(<FindingCard finding={finding} />);
    expect(screen.getByText("critical")).toBeInTheDocument();
    expect(screen.getByText(/SQL injection/)).toBeInTheDocument();
    expect(screen.getByText(/src\/users\/search\.py/)).toBeInTheDocument();
    expect(screen.getByText(/Lines 12–14/)).toBeInTheDocument();
    expect(screen.getByText(/Posted inline on GitHub/)).toBeInTheDocument();
    expect(screen.getByText(/parameterized query/)).toBeInTheDocument();
  });
});

describe("badges and states", () => {
  it("labels publication states without claiming success early", () => {
    const { rerender } = render(<PublicationBadge status="pending" />);
    expect(screen.getByText("pending")).toBeInTheDocument();
    rerender(<PublicationBadge status="published" />);
    expect(screen.getByText("published")).toBeInTheDocument();
    rerender(<PublicationBadge status={null} />);
    expect(screen.getByText("Not published")).toBeInTheDocument();
  });

  it("renders severity badges", () => {
    render(<SeverityBadge severity="high" />);
    expect(screen.getByText("high")).toBeInTheDocument();
  });

  it("renders empty state", () => {
    render(<EmptyState title="Nothing here" message="No data yet." />);
    expect(screen.getByText("Nothing here")).toBeInTheDocument();
    expect(screen.getByText("No data yet.")).toBeInTheDocument();
  });

  it("renders error state with retry callback", () => {
    let retried = false;
    render(<ErrorState error={new Error("boom")} onRetry={() => { retried = true; }} />);
    screen.getByRole("button", { name: /retry/i }).click();
    expect(retried).toBe(true);
  });
});

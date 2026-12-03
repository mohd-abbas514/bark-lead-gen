"""
tools/token_tracker.py

Tracks and reports prompt (input) and candidate (output) token usage across
all ADK agents, individual leads, and the complete pipeline run.
"""

from dataclasses import dataclass, field
import threading
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class AgentTokenStats:
    prompt_tokens: int = 0
    candidates_tokens: int = 0
    cached_tokens: int = 0
    thoughts_tokens: int = 0
    calls: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.candidates_tokens


@dataclass
class LeadTokenStats:
    project_id: int
    prompt_tokens: int = 0
    candidates_tokens: int = 0
    cached_tokens: int = 0
    thoughts_tokens: int = 0
    calls: int = 0
    is_dedup_reused: bool = False
    status: str = "pending"  # "enriched", "failed", "dedup_reused"
    agents: Dict[str, AgentTokenStats] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.candidates_tokens


class PipelineTokenTracker:
    """
    Thread-safe tracker for capturing input and output token metrics across
    the entire pipeline run, per-lead, and per-agent.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.total_prompt_tokens: int = 0
        self.total_candidates_tokens: int = 0
        self.total_cached_tokens: int = 0
        self.total_thoughts_tokens: int = 0
        self.total_llm_calls: int = 0
        self.agent_stats: Dict[str, AgentTokenStats] = {}
        self.lead_stats: Dict[int, LeadTokenStats] = {}

    @property
    def total_tokens(self) -> int:
        return self.total_prompt_tokens + self.total_candidates_tokens

    @staticmethod
    def _extract_field(obj: Any, *field_names: str) -> int:
        """Helper to extract an integer metric from either an object or a dictionary."""
        if obj is None:
            return 0
        for name in field_names:
            if isinstance(obj, dict):
                val = obj.get(name)
            else:
                val = getattr(obj, name, None)
            if val is not None:
                try:
                    return int(val)
                except (ValueError, TypeError):
                    continue
        return 0

    def record_usage(
        self,
        project_id: int,
        author: str,
        usage_metadata: Any,
    ) -> Tuple[int, int]:
        """
        Record a single event's token usage.
        Returns (prompt_tokens, candidates_tokens).
        """
        if not usage_metadata:
            return 0, 0

        p_cnt = self._extract_field(
            usage_metadata,
            "prompt_token_count",
            "prompt_tokens",
            "input_tokens",
            "input_token_count",
        )
        c_cnt = self._extract_field(
            usage_metadata,
            "candidates_token_count",
            "candidates_tokens",
            "completion_tokens",
            "output_tokens",
            "output_token_count",
        )
        cached_cnt = self._extract_field(
            usage_metadata,
            "cached_content_token_count",
            "cached_tokens",
            "cache_read_input_tokens",
        )
        thoughts_cnt = self._extract_field(
            usage_metadata,
            "thoughts_token_count",
            "reasoning_tokens",
        )

        with self._lock:
            self.total_prompt_tokens += p_cnt
            self.total_candidates_tokens += c_cnt
            self.total_cached_tokens += cached_cnt
            self.total_thoughts_tokens += thoughts_cnt
            self.total_llm_calls += 1

            # Per-agent metrics
            author_key = author or "unnamed_agent"
            if author_key not in self.agent_stats:
                self.agent_stats[author_key] = AgentTokenStats()
            ag_stat = self.agent_stats[author_key]
            ag_stat.prompt_tokens += p_cnt
            ag_stat.candidates_tokens += c_cnt
            ag_stat.cached_tokens += cached_cnt
            ag_stat.thoughts_tokens += thoughts_cnt
            ag_stat.calls += 1

            # Per-lead metrics
            if project_id not in self.lead_stats:
                self.lead_stats[project_id] = LeadTokenStats(project_id=project_id)
            ld_stat = self.lead_stats[project_id]
            ld_stat.prompt_tokens += p_cnt
            ld_stat.candidates_tokens += c_cnt
            ld_stat.cached_tokens += cached_cnt
            ld_stat.thoughts_tokens += thoughts_cnt
            ld_stat.calls += 1

            if author_key not in ld_stat.agents:
                ld_stat.agents[author_key] = AgentTokenStats()
            ld_ag = ld_stat.agents[author_key]
            ld_ag.prompt_tokens += p_cnt
            ld_ag.candidates_tokens += c_cnt
            ld_ag.cached_tokens += cached_cnt
            ld_ag.thoughts_tokens += thoughts_cnt
            ld_ag.calls += 1

        return p_cnt, c_cnt

    def record_dedup(self, project_id: int) -> None:
        """Mark a lead as deduplicated/reused (0 API tokens consumed)."""
        with self._lock:
            if project_id not in self.lead_stats:
                self.lead_stats[project_id] = LeadTokenStats(project_id=project_id)
            ld_stat = self.lead_stats[project_id]
            ld_stat.is_dedup_reused = True
            ld_stat.status = "dedup_reused"

    def record_lead_finished(self, project_id: int, status: str = "enriched") -> None:
        """Update final status for a lead."""
        with self._lock:
            if project_id not in self.lead_stats:
                self.lead_stats[project_id] = LeadTokenStats(project_id=project_id)
            self.lead_stats[project_id].status = status

    def get_lead_summary(self, project_id: int) -> str:
        """Return formatted single-line token usage summary for a finished lead."""
        with self._lock:
            stat = self.lead_stats.get(project_id)
            if not stat:
                return f"   📊 [TOKENS] Lead {project_id}: 0 tokens"
            if stat.is_dedup_reused:
                return f"   📊 [TOKENS] Lead {project_id}: 0 tokens (reused profile from deduplication)"

            cached_str = f" | Cached: {stat.cached_tokens:,}" if stat.cached_tokens > 0 else ""
            thoughts_str = f" | Thinking: {stat.thoughts_tokens:,}" if stat.thoughts_tokens > 0 else ""
            return (
                f"   📊 [TOKENS] Lead {project_id} used {stat.total_tokens:,} tokens "
                f"(Prompt: {stat.prompt_tokens:,} | Output: {stat.candidates_tokens:,}{cached_str}{thoughts_str})"
            )

    def format_pipeline_summary(self) -> str:
        """Generate a complete, formatted report of token usage across the pipeline."""
        with self._lock:
            total_leads = len(self.lead_stats)
            dedup_count = sum(1 for s in self.lead_stats.values() if s.is_dedup_reused)
            failed_count = sum(1 for s in self.lead_stats.values() if s.status == "failed")
            enriched_count = total_leads - dedup_count - failed_count

            sep = "=" * 76
            sub_sep = "-" * 76

            lines = [
                "",
                sep,
                "                    📊 COMPLETE PIPELINE TOKEN USAGE SUMMARY",
                sep,
                f"  Leads Processed:             {total_leads} "
                f"({enriched_count} enriched via API, {dedup_count} deduped/0 tokens, {failed_count} failed)",
                f"  Total LLM Invocations/Turns: {self.total_llm_calls}",
                sub_sep,
                "  TOKEN USAGE BREAKDOWN:",
                sub_sep,
                f"  {'📥 Total Input (Prompt) Tokens:':<36} {self.total_prompt_tokens:>10,}",
                f"  {'📤 Total Output (Candidate) Tokens:':<36} {self.total_candidates_tokens:>10,}",
            ]

            if self.total_cached_tokens > 0:
                lines.append(f"  {'💾 Cached Input Tokens:':<36} {self.total_cached_tokens:>10,}")
            if self.total_thoughts_tokens > 0:
                lines.append(f"  {'🧠 Thinking / Reasoning Tokens:':<36} {self.total_thoughts_tokens:>10,}")

            lines.extend([
                sub_sep,
                f"  {'⚡ TOTAL TOKEN USAGE:':<36} {self.total_tokens:>10,}",
                sub_sep,
            ])

            if self.agent_stats:
                lines.append("  BREAKDOWN BY AGENT:")
                lines.append(sub_sep)
                for agent_name, ag_stat in sorted(self.agent_stats.items()):
                    lines.append(
                        f"  • {agent_name:<24} Input: {ag_stat.prompt_tokens:>8,}  |  "
                        f"Output: {ag_stat.candidates_tokens:>7,}  |  "
                        f"Total: {ag_stat.total_tokens:>8,}  ({ag_stat.calls} calls)"
                    )
                lines.append(sub_sep)

            if len(self.lead_stats) > 1:
                lines.append("  BREAKDOWN BY LEAD:")
                lines.append(sub_sep)
                for pid, lstat in sorted(self.lead_stats.items()):
                    if lstat.is_dedup_reused:
                        lines.append(f"  • Lead {pid:<10} Deduplicated (0 tokens)")
                    else:
                        lines.append(
                            f"  • Lead {pid:<10} Input: {lstat.prompt_tokens:>8,}  |  "
                            f"Output: {lstat.candidates_tokens:>7,}  |  "
                            f"Total: {lstat.total_tokens:>8,}  [{lstat.status}]"
                        )
                lines.append(sub_sep)

            lines.append(sep)
            lines.append("")
            return "\n".join(lines)

    def print_pipeline_summary(self) -> None:
        """Print the complete pipeline token usage summary directly to the terminal."""
        print(self.format_pipeline_summary())

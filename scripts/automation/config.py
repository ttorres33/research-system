"""Load the plugin's user configuration.

The config lives outside the plugin directory (~/.claude/research-system-config/) so
it survives plugin updates. Both automation scripts and the utilities import this one
loader; do not copy it into another script.
"""

from pathlib import Path
from typing import NamedTuple

import yaml

CONFIG_PATH = Path.home() / ".claude" / "research-system-config" / "config.yaml"

SCHOLAR_MAX_NUM = 20            # SerpAPI returns at most 20 Google Scholar results per search
SCHOLAR_DEFAULT_BUDGET = 50     # 250 free searches a month / the 5 Sundays a billing month can hold
SCHOLAR_DEFAULT_SEARCH_DAYS = 7


class ScholarSettings(NamedTuple):
    num: int            # results asked for per search
    budget: int         # searches per Sunday, counted per calendar day
    search_days: int    # only sets the earliest year searched (as_ylo)
    warnings: list      # problems with the configured values, for the log


def load_config(config_path=CONFIG_PATH):
    """Return the parsed config.yaml after checking that research_root exists."""
    config_path = Path(config_path)
    if not config_path.exists():
        raise FileNotFoundError(
            f"Config file not found at {config_path}\n"
            f"Please create ~/.claude/research-system-config/config.yaml\n"
            f"See the plugin's config/config.template.yaml for reference."
        )

    with open(config_path, "r") as f:
        config = yaml.safe_load(f)

    research_root = Path(config["paths"]["research_root"]).expanduser().resolve()
    if not research_root.exists():
        raise ValueError(f"research_root does not exist: {research_root}\nPlease check your config.yaml file.")
    if not research_root.is_dir():
        raise ValueError(f"research_root is not a directory: {research_root}\nPlease check your config.yaml file.")

    return config


def data_dir(config):
    """The tracking directory ({research_root}/{paths.data}) as a Path."""
    research_root = Path(config["paths"]["research_root"]).expanduser().resolve()
    return research_root / config["paths"]["data"]


def scholar_settings(config):
    """The google_scholar settings with their defaults. A missing block or key uses the
    default; a value that is not a whole number of 1 or more uses it too, with a warning."""
    section = (config or {}).get("google_scholar") or {}
    warnings = []

    def whole_number(key, default):
        value = section.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            warnings.append(f"google_scholar.{key} {value!r} is not a whole number of 1 or more; using {default}")
            return default
        return value

    num = whole_number("max_results", SCHOLAR_MAX_NUM)
    if num > SCHOLAR_MAX_NUM:
        warnings.append(f"google_scholar.max_results {num} is above SerpAPI's limit; using {SCHOLAR_MAX_NUM}")
        num = SCHOLAR_MAX_NUM
    budget = whole_number("searches_per_sunday", SCHOLAR_DEFAULT_BUDGET)
    search_days = whole_number("search_days", SCHOLAR_DEFAULT_SEARCH_DAYS)
    return ScholarSettings(num, budget, search_days, warnings)

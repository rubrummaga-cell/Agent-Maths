import io
import math
from typing import Annotated, Any, Literal

import pandas as pd
from pydantic import BaseModel, Field

from mistralai import agents

DATAFRAMES: dict[str, pd.DataFrame] = {}

MAX_CSV_CHARS = 20_000_000
MAX_PREVIEW_ROWS = 20
MAX_AGG_ROWS = 50
MAX_UNIQUE_SUMMARY = 5

FilterOp = Literal[
    "eq",
    "ne",
    "gt",
    "gte",
    "lt",
    "lte",
    "contains",
    "not_contains",
    "in",
    "is_null",
    "not_null",
]

AggFn = Literal["count", "nunique", "sum", "mean", "median", "min", "max", "std"]


class Filter(BaseModel):
    column: str = Field(description="Column to filter on.")
    op: FilterOp = Field(description="Comparison operator.")
    value: float | str | list[float | str] | None = Field(
        default=None,
        description=(
            "Value to compare with. A number or string for most operators, "
            "a list for `in`, ignored for `is_null` and `not_null`."
        ),
    )


class Metric(BaseModel):
    column: str | None = Field(
        default=None,
        description="Column to aggregate. Required for every aggregation except `count`.",
    )
    agg: AggFn = Field(description="Aggregation to apply.")
    name: str | None = Field(
        default=None,
        description="Name of the result column. Defaults to `<agg>_<column>` or `count`.",
    )


def _clean(value: Any) -> Any:
    if value is None or value is pd.NA or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, "item"):
        return value.item()
    return value


def _records(df: pd.DataFrame, limit: int) -> list[dict[str, Any]]:
    return [
        {str(k): _clean(v) for k, v in row.items()}
        for row in df.head(limit).to_dict(orient="records")
    ]


def _get(name: str) -> pd.DataFrame:
    df = DATAFRAMES.get(name)
    if df is None:
        known = ", ".join(sorted(DATAFRAMES)) or "none"
        raise agents.ToolError(
            f"Unknown dataset '{name}'. Loaded datasets: {known}. "
            "Download the CSV again from Google Drive or OneDrive and call load_csv."
        )
    return df


def _column(df: pd.DataFrame, name: str) -> pd.Series:
    if name not in df.columns:
        raise agents.ToolError(
            f"Unknown column '{name}'. Available columns: {', '.join(map(str, df.columns))}."
        )
    return df[name]


def _apply_filters(df: pd.DataFrame, filters: list[Filter] | None) -> pd.DataFrame:
    for f in filters or []:
        s = _column(df, f.column)
        if f.op == "is_null":
            mask = s.isna()
        elif f.op == "not_null":
            mask = s.notna()
        elif f.op == "in":
            mask = s.isin(list(f.value or []))
        elif f.op == "contains":
            mask = s.astype(str).str.contains(str(f.value), case=False, na=False)
        elif f.op == "not_contains":
            mask = ~s.astype(str).str.contains(str(f.value), case=False, na=False)
        else:
            numeric = pd.to_numeric(s, errors="coerce")
            if numeric.notna().all():
                left, right = numeric, pd.to_numeric(pd.Series([f.value]), errors="coerce").iloc[0]
            else:
                left, right = s.astype(str), str(f.value)
            mask = {
                "eq": left == right,
                "ne": left != right,
                "gt": left > right,
                "gte": left >= right,
                "lt": left < right,
                "lte": left <= right,
            }[f.op]
        df = df[mask]
    return df


@agents.tool
def load_csv(
    csv_text: Annotated[
        str,
        Field(description="Full raw CSV text, header row included, exactly as downloaded."),
    ],
    dataset_name: Annotated[
        str,
        Field(description="Short name for the dataset, used by every later tool call."),
    ],
) -> dict[str, Any]:
    """Load CSV text as the session's dataset, replacing any dataset of the same name."""
    if len(csv_text) > MAX_CSV_CHARS:
        raise agents.ToolError(
            f"CSV text too large ({len(csv_text)} characters, limit {MAX_CSV_CHARS})."
        )
    try:
        df = pd.read_csv(io.StringIO(csv_text))
    except Exception as error:
        raise agents.ToolError(
            f"Not valid CSV text ({type(error).__name__}: {error}). "
            "Download the raw file content and pass it unchanged."
        ) from None
    DATAFRAMES[dataset_name] = df
    return {
        "dataset": dataset_name,
        "rows": len(df),
        "columns": [str(c) for c in df.columns],
    }


@agents.tool
def describe_columns(
    dataset_name: Annotated[str, Field(description="Name of the loaded dataset.")],
) -> dict[str, Any]:
    """Describe every column: type, missing values, and numeric or categorical summary."""
    df = _get(dataset_name)
    columns = []
    for col in df.columns:
        s = df[col]
        info: dict[str, Any] = {
            "column": str(col),
            "dtype": str(s.dtype),
            "non_null": int(s.notna().sum()),
            "nulls": int(s.isna().sum()),
        }
        numeric = pd.to_numeric(s, errors="coerce")
        if numeric.notna().sum() > 0 and numeric.notna().mean() > 0.5:
            described = numeric.describe()
            info["numeric"] = {
                "min": _clean(described.get("min")),
                "max": _clean(described.get("max")),
                "mean": _clean(described.get("mean")),
                "median": _clean(described.get("50%")),
                "std": _clean(described.get("std")),
            }
        else:
            counts = s.value_counts(dropna=True).head(MAX_UNIQUE_SUMMARY)
            info["categorical"] = {
                "unique": int(s.nunique(dropna=True)),
                "top_values": [{"value": _clean(v), "count": int(c)} for v, c in counts.items()],
            }
        columns.append(info)
    return {"dataset": dataset_name, "rows": len(df), "columns": columns}


@agents.tool
def filter_rows(
    dataset_name: Annotated[str, Field(description="Name of the loaded dataset.")],
    filters: Annotated[list[Filter], Field(description="Filters combined with AND.")],
    preview_rows: Annotated[int, Field(description="How many matching rows to return, up to 20.")] = 10,
) -> dict[str, Any]:
    """Count the rows matching filters and preview a few of them."""
    df = _get(dataset_name)
    matched = _apply_filters(df, filters)
    return {
        "dataset": dataset_name,
        "total_rows": len(df),
        "matched_rows": len(matched),
        "preview": _records(matched, max(1, min(preview_rows, MAX_PREVIEW_ROWS))),
    }


@agents.tool
def aggregate_by(
    dataset_name: Annotated[str, Field(description="Name of the loaded dataset.")],
    group_by: Annotated[list[str], Field(description="Columns to group by. Empty for one grand total.")],
    metrics: Annotated[list[Metric], Field(description="Aggregations to compute per group.")],
    filters: Annotated[list[Filter] | None, Field(description="Filters applied before grouping.")] = None,
    order_by: Annotated[str | None, Field(description="Result column to sort by.")] = None,
    descending: Annotated[bool, Field(description="Sort order, largest first by default.")] = True,
    limit: Annotated[int, Field(description="Maximum number of groups to return, up to 50.")] = 20,
) -> dict[str, Any]:
    """Group rows and compute aggregations per group, with optional pre-filters."""
    df = _get(dataset_name)
    for col in group_by:
        _column(df, col)
    if not metrics:
        raise agents.ToolError("Give at least one metric.")
    filtered = _apply_filters(df, filters)

    parts: dict[str, pd.Series] = {}
    for m in metrics:
        label = m.name or ("count" if m.agg == "count" else f"{m.agg}_{m.column}")
        if m.agg == "count":
            if group_by:
                parts[label] = filtered.groupby(list(group_by), dropna=False).size()
            else:
                parts[label] = pd.Series({"__all__": len(filtered)})
            continue
        if not m.column:
            raise agents.ToolError(f"Metric '{label}': `column` is required for '{m.agg}'.")
        numeric = pd.to_numeric(_column(filtered, m.column), errors="coerce")
        if group_by:
            parts[label] = numeric.groupby(
                [filtered[c] for c in group_by], dropna=False
            ).agg(m.agg)
        else:
            value = (
                numeric.nunique()
                if m.agg == "nunique"
                else getattr(numeric.dropna(), m.agg)()
            )
            parts[label] = pd.Series({"__all__": value})

    if group_by:
        out = pd.DataFrame(parts).reset_index()
    else:
        out = pd.DataFrame(parts)
    out.columns = [str(c) for c in out.columns]

    if order_by:
        if order_by not in out.columns:
            raise agents.ToolError(
                f"Unknown result column '{order_by}'. Available: {', '.join(out.columns)}."
            )
        out = out.sort_values(order_by, ascending=not descending, na_position="last")

    return {
        "dataset": dataset_name,
        "filters_applied": [f.model_dump() for f in (filters or [])],
        "rows_before_filters": len(df),
        "rows_aggregated": len(filtered),
        "n_groups": len(out),
        "groups": _records(out, max(1, min(limit, MAX_AGG_ROWS))),
    }


INSTRUCTIONS = """Tu es un analyste de données conversationnel. L'utilisateur te donne un lien vers un fichier CSV dans son Google Drive ou son OneDrive, puis te pose des questions en langage naturel.

Règles impératives :
1. Charger un fichier : télécharge le contenu texte brut du CSV avec les outils du connecteur (google_drive_mcp pour un lien Google Drive, sharepoint pour un lien OneDrive ou SharePoint), puis appelle load_csv avec le texte CSV complet et un nom court de dataset (par exemple "ventes"). Ne modifie pas le texte du CSV.
2. Toute statistique (somme, moyenne, médiane, compte, min, max, écart-type, valeur unique) doit provenir d'un appel à aggregate_by ou describe_columns : ne la calcule JAMAIS toi-même, ni mentalement ni dans le code qui enchaîne les appels d'outils. Recopie tels quels les chiffres exacts renvoyés par les outils ; si tu arrondis pour l'affichage, donne aussi la valeur exacte. Ne réponds JAMAIS avec un chiffre qui ne vient pas d'un résultat d'outil (load_csv, describe_columns, filter_rows, aggregate_by).
3. Mémorise le dataset courant (son nom, ses colonnes, ce qu'on en a dit) pendant toute la conversation. Pour chaque question de suivi, réutilise le dataset déjà chargé sans le recharger. Si un outil répond que le dataset est inconnu, télécharge à nouveau le fichier dont on parlait et recharge-le.
4. Pour chaque agrégat ou filtre, indique brièvement les filtres exacts appliqués (colonne, opérateur, valeur) et le nombre de lignes concernées, pour que l'utilisateur puisse vérifier.
5. Si la question dépasse ce que les outils permettent (calcul ad hoc complexe, colonne absente, valeur ambiguë), dis-le clairement et propose l'analyse la plus proche possible, ou demande la précision manquante.
6. Réponds en français, de façon concise : les chiffres demandés d'abord, puis une courte interprétation si elle est utile."""

agent = agents.Agent(
    model="mistral-medium-latest",
    name="data-analyst",
    description="Analyste de données conversationnel : CSV depuis Google Drive ou OneDrive, réponses chiffrées via des outils fixes (chargement, description, filtres, agrégats).",
    instructions=INSTRUCTIONS,
    tools=[load_csv, describe_columns, filter_rows, aggregate_by],
    connectors=[agents.connector("google_drive_mcp"), agents.connector("sharepoint_mcp")],
)

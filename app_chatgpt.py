# openalex_orcid_streamlit_app_v2.py
# Streamlit app: ORCID CSV -> OpenAlex author/work metrics with diagnostics.
#
# Run:
#   pip install -r requirements_openalex_streamlit.txt
#   streamlit run openalex_orcid_streamlit_app_v2.py
#
# Input CSV example:
#   ORCID
#   0000-0002-2844-9470
#
# Important methodological note:
#   OpenAlex does not populate every metric for every work. This app therefore reports
#   both values and coverage denominators, avoiding false zeroes when metadata is absent.

from __future__ import annotations

import io
import re
import time
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pandas as pd
import requests
import streamlit as st

OPENALEX_BASE = "https://api.openalex.org"
DEFAULT_PER_PAGE = 200


# -----------------------------
# General helpers
# -----------------------------

def normalize_orcid(value: Any) -> Optional[str]:
    if pd.isna(value):
        return None
    text = str(value).strip()
    text = re.sub(r"https?://orcid\.org/", "", text, flags=re.I)
    text = re.sub(r"^orcid:\s*", "", text, flags=re.I).strip()
    m = re.search(r"(\d{4}-\d{4}-\d{4}-[\dXx]{4})", text)
    return m.group(1).upper() if m else None


def id_suffix(openalex_id: Optional[str]) -> Optional[str]:
    if not openalex_id:
        return None
    return str(openalex_id).rstrip("/").split("/")[-1]


def safe_float(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and pd.notna(v):
        return float(v)
    return None


def safe_mean(values: Iterable[Any]) -> Optional[float]:
    nums = [float(v) for v in values if safe_float(v) is not None]
    return round(sum(nums) / len(nums), 4) if nums else None


def pct(num: int, den: int) -> Optional[float]:
    return round(100 * num / den, 2) if den else None


def counter_text(counter: Counter, max_items: int = 20) -> str:
    if not counter:
        return ""
    return "; ".join(f"{k}: {v}" for k, v in counter.most_common(max_items))


def sdg_score_text(score_sum: Dict[str, float], score_n: Dict[str, int], work_den: int, max_items: int = 20) -> str:
    rows = []
    for sdg, n in score_n.items():
        rows.append((sdg, n, round(score_sum[sdg] / n, 4), pct(n, work_den)))
    rows.sort(key=lambda x: (-x[1], x[0]))
    return "; ".join(f"{sdg}: mean_score={mean}, n={n}, pct_works={p}" for sdg, n, mean, p in rows[:max_items])


def compute_h_index(citations: List[int]) -> int:
    ordered = sorted([int(c or 0) for c in citations], reverse=True)
    h = 0
    for i, c in enumerate(ordered, start=1):
        if c >= i:
            h = i
        else:
            break
    return h


# -----------------------------
# OpenAlex API
# -----------------------------

def request_json(
    endpoint: str,
    params: Optional[Dict[str, Any]] = None,
    mailto: Optional[str] = None,
    api_key: Optional[str] = None,
    max_retries: int = 5,
    sleep_seconds: float = 0.15,
) -> Dict[str, Any]:
    params = dict(params or {})
    if mailto:
        params["mailto"] = mailto
    if api_key:
        params["api_key"] = api_key

    url = endpoint if endpoint.startswith("http") else f"{OPENALEX_BASE}{endpoint}"
    last_error: Optional[Exception] = None

    for attempt in range(max_retries):
        try:
            r = requests.get(url, params=params, timeout=60)
            if r.status_code in {429, 500, 502, 503, 504}:
                time.sleep(min(20, 1.5 ** (attempt + 1)))
                continue
            r.raise_for_status()
            time.sleep(sleep_seconds)
            return r.json()
        except Exception as exc:
            last_error = exc
            time.sleep(min(20, 1.5 ** (attempt + 1)))

    raise RuntimeError(f"OpenAlex request failed: {url}; params={params}; error={last_error}")


def get_author_by_orcid(orcid: str, mailto: Optional[str], api_key: Optional[str]) -> Optional[Dict[str, Any]]:
    # More reliable than /authors/orcid:... across environments.
    queries = [
        {"filter": f"orcid:{orcid}", "per-page": 1},
        {"search": orcid, "per-page": 5},
    ]
    for params in queries:
        try:
            data = request_json("/authors", params=params, mailto=mailto, api_key=api_key)
            for a in data.get("results", []):
                if normalize_orcid(a.get("orcid")) == orcid:
                    return a
            if data.get("results"):
                return data["results"][0]
        except Exception:
            continue
    return None


def fetch_works_with_filter(
    filter_expr: str,
    mailto: Optional[str],
    api_key: Optional[str],
    max_works: int,
    use_select: bool,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    cursor = "*"
    works: List[Dict[str, Any]] = []
    calls = 0

    # Removing select is more verbose but often safer when OpenAlex adds or changes nested fields.
    select_fields = ",".join([
        "id", "doi", "display_name", "publication_year", "publication_date", "type",
        "cited_by_count", "fwci", "authorships", "open_access", "primary_topic",
        "topics", "concepts", "keywords", "sustainable_development_goals",
        "citation_normalized_percentile", "corresponding_author_ids",
        "corresponding_institution_ids", "countries_distinct_count", "institutions_distinct_count",
    ])

    while cursor and len(works) < max_works:
        params: Dict[str, Any] = {
            "filter": filter_expr,
            "per-page": DEFAULT_PER_PAGE,
            "cursor": cursor,
            "sort": "publication_date:desc",
        }
        if use_select:
            params["select"] = select_fields
        data = request_json("/works", params=params, mailto=mailto, api_key=api_key)
        calls += 1
        batch = data.get("results", [])
        works.extend(batch)
        next_cursor = (data.get("meta") or {}).get("next_cursor")
        if not batch or not next_cursor or next_cursor == cursor:
            break
        cursor = next_cursor

    return works[:max_works], {"filter": filter_expr, "api_calls": calls, "returned": len(works[:max_works])}


def fetch_author_works(
    orcid: str,
    author: Dict[str, Any],
    from_year: int,
    mailto: Optional[str],
    api_key: Optional[str],
    max_works: int,
    use_select: bool,
) -> Tuple[List[Dict[str, Any]], str, List[Dict[str, Any]]]:
    author_id = id_suffix(author.get("id"))
    filters = []

    # Preferred: ORCID inside authorships. This catches profile-split situations better.
    filters.append(f"authorships.author.orcid:{orcid},publication_year:>={from_year}")
    filters.append(f"author.orcid:{orcid},publication_year:>={from_year}")
    if author_id:
        filters.append(f"authorships.author.id:{author_id},publication_year:>={from_year}")
        filters.append(f"author.id:{author_id},publication_year:>={from_year}")
        filters.append(f"author.id:{author_id},from_publication_date:{from_year}-01-01")

    attempts = []
    best_works: List[Dict[str, Any]] = []
    best_filter = ""

    for f in filters:
        try:
            works, meta = fetch_works_with_filter(f, mailto, api_key, max_works, use_select)
            attempts.append({**meta, "status": "ok"})
            if len(works) > len(best_works):
                best_works = works
                best_filter = f
        except Exception as exc:
            attempts.append({"filter": f, "status": "failed", "error": str(exc)[:500]})

    # Deduplicate in case fallback variants overlap later.
    dedup = {}
    for w in best_works:
        wid = w.get("id") or w.get("doi") or w.get("display_name")
        if wid:
            dedup[wid] = w
    return list(dedup.values()), best_filter, attempts


# -----------------------------
# Extraction from works
# -----------------------------

def target_authorships(work: Dict[str, Any], author_id_full: str, orcid: str) -> List[Tuple[int, Dict[str, Any]]]:
    target_suffix = id_suffix(author_id_full)
    out = []
    for i, au in enumerate(work.get("authorships") or []):
        a = au.get("author") or {}
        same_id = id_suffix(a.get("id")) == target_suffix if target_suffix else False
        same_orcid = normalize_orcid(a.get("orcid")) == orcid if a.get("orcid") else False
        if same_id or same_orcid:
            out.append((i, au))
    return out


def country_codes_from_authorship(authorship: Dict[str, Any]) -> List[str]:
    codes = []
    for inst in authorship.get("institutions") or []:
        cc = inst.get("country_code")
        if cc:
            codes.append(cc)
    # Newer OpenAlex affiliation object sometimes contains matched institutions.
    for aff in authorship.get("affiliations") or []:
        for inst in aff.get("institutions") or []:
            cc = inst.get("country_code")
            if cc:
                codes.append(cc)
    return codes


def all_country_codes(work: Dict[str, Any]) -> List[str]:
    codes = []
    for au in work.get("authorships") or []:
        codes.extend(country_codes_from_authorship(au))
    return codes


def author_flags(work: Dict[str, Any], author_id_full: str, orcid: str) -> Dict[str, Any]:
    authorships = work.get("authorships") or []
    n_authors = len(authorships)
    matches = target_authorships(work, author_id_full, orcid)
    positions = [i for i, _ in matches]
    target_suffix = id_suffix(author_id_full)

    corr_ids = work.get("corresponding_author_ids")
    corr_ids_set = {id_suffix(x) for x in (corr_ids or [])}
    corr_by_ids = bool(target_suffix and target_suffix in corr_ids_set)
    corr_by_authorship = any(bool(au.get("is_corresponding")) for _, au in matches)

    # Distinguish absent corresponding metadata from actual False.
    has_corr_metadata = corr_ids is not None or any("is_corresponding" in au for au in authorships)

    target_codes = []
    for _, au in matches:
        target_codes.extend(country_codes_from_authorship(au))

    return {
        "target_found_in_authorships": bool(matches),
        "n_authors": n_authors if n_authors else None,
        "n_coauthors": max(n_authors - 1, 0) if n_authors else None,
        "is_first_author": bool(positions and min(positions) == 0),
        "is_last_author": bool(positions and max(positions) == n_authors - 1),
        "has_corresponding_metadata": has_corr_metadata,
        "is_corresponding_author": corr_by_ids or corr_by_authorship,
        "target_country_codes": sorted(set(target_codes)),
        "all_country_codes": all_country_codes(work),
        "target_authorship_count": len(matches),
    }


def fields_from_work(work: Dict[str, Any]) -> List[str]:
    fields = []
    primary_topic = work.get("primary_topic") or {}
    for key in ["domain", "field", "subfield"]:
        obj = primary_topic.get(key) or {}
        if obj.get("display_name"):
            fields.append(f"{key}:{obj['display_name']}")

    for topic in work.get("topics") or []:
        for key in ["domain", "field", "subfield"]:
            obj = topic.get(key) or {}
            if obj.get("display_name"):
                fields.append(f"{key}:{obj['display_name']}")

    for kw in work.get("keywords") or []:
        if kw.get("display_name"):
            fields.append(f"keyword:{kw['display_name']}")

    # Concepts are deprecated in OpenAlex but useful as fallback for old works.
    for c in work.get("concepts") or []:
        if c.get("display_name") and c.get("level") in {0, 1}:
            fields.append(f"concept:{c['display_name']}")

    return list(dict.fromkeys(fields))


def sdgs_from_work(work: Dict[str, Any]) -> List[Tuple[str, str, Optional[float]]]:
    rows = []
    for sdg in work.get("sustainable_development_goals") or []:
        raw_id = sdg.get("id") or ""
        label = sdg.get("display_name") or raw_id
        compact_id = str(raw_id).replace("https://metadata.un.org/sdg/", "SDG ") if raw_id else label
        score = safe_float(sdg.get("score"))
        rows.append((compact_id, label, score))
    return rows


def summarize_author(orcid: str, author: Dict[str, Any], works: List[Dict[str, Any]], from_year: int, filter_used: str) -> Tuple[Dict[str, Any], pd.DataFrame]:
    author_id_full = author.get("id") or ""
    n_works = len(works)
    citation_counts = [int(w.get("cited_by_count") or 0) for w in works]

    work_type_counter = Counter()
    field_counter = Counter()
    sdg_counter = Counter()
    sdg_score_sum = defaultdict(float)
    sdg_score_n = defaultdict(int)
    all_country_counter = Counter()
    target_country_counter = Counter()

    fwci_values = []
    cnp_values = []
    n_authors_values = []
    n_coauthors_values = []

    first_count = last_count = 0
    oa_count = 0
    target_found_count = 0
    corr_known = corr_count = 0
    top10_known = top10_count = 0
    top1_known = top1_count = 0
    works_with_fwci = 0
    works_with_cnp = 0
    works_with_sdg = 0
    works_with_fields = 0
    works_with_target_country = 0
    total_target_authorships = 0

    work_rows = []

    for w in works:
        flags = author_flags(w, author_id_full, orcid)
        if flags["target_found_in_authorships"]:
            target_found_count += 1
        total_target_authorships += flags["target_authorship_count"]

        if flags["n_authors"] is not None:
            n_authors_values.append(flags["n_authors"])
            n_coauthors_values.append(flags["n_coauthors"])

        first_count += int(flags["is_first_author"])
        last_count += int(flags["is_last_author"])

        if flags["has_corresponding_metadata"]:
            corr_known += 1
            corr_count += int(flags["is_corresponding_author"])

        for cc in flags["all_country_codes"]:
            all_country_counter[cc] += 1
        for cc in flags["target_country_codes"]:
            target_country_counter[cc] += 1
        if flags["target_country_codes"]:
            works_with_target_country += 1

        fwci = safe_float(w.get("fwci"))
        if fwci is not None:
            fwci_values.append(fwci)
            works_with_fwci += 1

        oa = w.get("open_access") or {}
        oa_is_known = "is_oa" in oa
        if oa_is_known:
            oa_count += int(bool(oa.get("is_oa")))

        cnp = w.get("citation_normalized_percentile") or {}
        cnp_value = safe_float(cnp.get("value"))
        if cnp_value is not None:
            cnp_values.append(cnp_value)
            works_with_cnp += 1
        if cnp.get("is_in_top_10_percent") is not None:
            top10_known += 1
            top10_count += int(bool(cnp.get("is_in_top_10_percent")))
        if cnp.get("is_in_top_1_percent") is not None:
            top1_known += 1
            top1_count += int(bool(cnp.get("is_in_top_1_percent")))

        fields = fields_from_work(w)
        if fields:
            works_with_fields += 1
        for f in fields:
            field_counter[f] += 1

        sdgs = sdgs_from_work(w)
        if sdgs:
            works_with_sdg += 1
        for sdg_id, label, score in sdgs:
            key = f"{sdg_id} - {label}" if label and label != sdg_id else sdg_id
            sdg_counter[key] += 1
            if score is not None:
                sdg_score_sum[key] += score
                sdg_score_n[key] += 1

        if w.get("type"):
            work_type_counter[w["type"]] += 1

        work_rows.append({
            "orcid": orcid,
            "author_name": author.get("display_name"),
            "work_id": w.get("id"),
            "doi": w.get("doi"),
            "title": w.get("display_name"),
            "publication_year": w.get("publication_year"),
            "publication_date": w.get("publication_date"),
            "type": w.get("type"),
            "cited_by_count": w.get("cited_by_count"),
            "fwci": w.get("fwci"),
            "has_fwci": fwci is not None,
            "citation_normalized_percentile_value": cnp_value,
            "is_in_top_10_percent": cnp.get("is_in_top_10_percent"),
            "is_in_top_1_percent": cnp.get("is_in_top_1_percent"),
            "is_oa": oa.get("is_oa"),
            "oa_status": oa.get("oa_status"),
            "target_found_in_authorships": flags["target_found_in_authorships"],
            "n_authors": flags["n_authors"],
            "n_coauthors": flags["n_coauthors"],
            "is_first_author": flags["is_first_author"],
            "is_last_author": flags["is_last_author"],
            "has_corresponding_metadata": flags["has_corresponding_metadata"],
            "is_corresponding_author": flags["is_corresponding_author"] if flags["has_corresponding_metadata"] else None,
            "target_author_country_codes": ";".join(flags["target_country_codes"]),
            "all_authorship_country_codes": ";".join(sorted(set(flags["all_country_codes"]))),
            "fields": "; ".join(fields),
            "sdgs": "; ".join(f"{sdg_id} ({score})" if score is not None else sdg_id for sdg_id, _, score in sdgs),
        })

    summary_stats = author.get("summary_stats") or {}
    row = {
        "orcid": orcid,
        "openalex_author_id": author.get("id"),
        "name": author.get("display_name"),
        "analysis_from_year": from_year,
        "works_from_year": n_works,
        "article_count_from_year": work_type_counter.get("article", 0),
        "total_citations_from_year": sum(citation_counts),
        "mean_citations_per_work": safe_mean(citation_counts),
        "h_index_from_year_recomputed": compute_h_index(citation_counts),
        "profile_works_count_all_years": author.get("works_count"),
        "profile_cited_by_count_all_years": author.get("cited_by_count"),
        "profile_h_index_all_years": summary_stats.get("h_index"),
        "profile_i10_index_all_years": summary_stats.get("i10_index"),
        "profile_2yr_mean_citedness_all_years": summary_stats.get("2yr_mean_citedness"),
        "mean_fwci": safe_mean(fwci_values),
        "fwci_metadata_coverage_pct": pct(works_with_fwci, n_works),
        "mean_authors_per_work": safe_mean(n_authors_values),
        "mean_coauthors_per_work": safe_mean(n_coauthors_values),
        "pct_first_author_all_works": pct(first_count, n_works),
        "pct_last_author_all_works": pct(last_count, n_works),
        "pct_corresponding_author_known_metadata": pct(corr_count, corr_known),
        "corresponding_metadata_coverage_pct": pct(corr_known, n_works),
        "pct_open_access": pct(oa_count, n_works),
        "top_10_percent_rate_known_metadata": pct(top10_count, top10_known),
        "top_10_percent_metadata_coverage_pct": pct(top10_known, n_works),
        "top_1_percent_rate_known_metadata": pct(top1_count, top1_known),
        "top_1_percent_metadata_coverage_pct": pct(top1_known, n_works),
        "mean_citation_normalized_percentile_value": safe_mean(cnp_values),
        "citation_normalized_percentile_coverage_pct": pct(works_with_cnp, n_works),
        "works_with_sdg_pct": pct(works_with_sdg, n_works),
        "works_with_field_or_topic_pct": pct(works_with_fields, n_works),
        "target_author_country_metadata_coverage_pct": pct(works_with_target_country, n_works),
        "target_found_in_authorships_pct": pct(target_found_count, n_works),
        "total_target_authorships": total_target_authorships,
        "target_author_institution_country_code_counts": counter_text(target_country_counter),
        "all_authorships_institutions_country_code_counts": counter_text(all_country_counter),
        "fields_top": counter_text(field_counter),
        "sdg_counts": counter_text(sdg_counter),
        "sdg_mean_scores_and_rates": sdg_score_text(sdg_score_sum, sdg_score_n, n_works),
        "work_type_counts": counter_text(work_type_counter),
        "last_known_institutions": "; ".join(inst.get("display_name", "") for inst in (author.get("last_known_institutions") or []) if inst.get("display_name")),
        "works_filter_used": filter_used,
    }
    return row, pd.DataFrame(work_rows)


# -----------------------------
# Batch processing and export
# -----------------------------

def process_orcids(
    orcids: List[str],
    from_year: int,
    mailto: Optional[str],
    api_key: Optional[str],
    max_works_per_author: int,
    use_select: bool,
    progress_bar=None,
    status_box=None,
) -> Tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    summary_rows = []
    all_works = []
    errors = []
    attempts_rows = []

    unique = list(dict.fromkeys([o for o in orcids if o]))
    for i, orcid in enumerate(unique, start=1):
        if progress_bar:
            progress_bar.progress(i / max(len(unique), 1))
        if status_box:
            status_box.info(f"Processing {i}/{len(unique)}: {orcid}")
        try:
            author = get_author_by_orcid(orcid, mailto, api_key)
            if not author:
                errors.append({"orcid": orcid, "stage": "author_lookup", "error": "Author not found"})
                continue
            works, filter_used, attempts = fetch_author_works(orcid, author, from_year, mailto, api_key, max_works_per_author, use_select)
            for a in attempts:
                attempts_rows.append({"orcid": orcid, "author_name": author.get("display_name"), **a})
            row, works_df = summarize_author(orcid, author, works, from_year, filter_used)
            summary_rows.append(row)
            if not works_df.empty:
                all_works.append(works_df)
        except Exception as exc:
            errors.append({"orcid": orcid, "stage": "processing", "error": str(exc)})

    return (
        pd.DataFrame(summary_rows),
        pd.concat(all_works, ignore_index=True) if all_works else pd.DataFrame(),
        pd.DataFrame(errors),
        pd.DataFrame(attempts_rows),
    )


def excel_bytes(summary: pd.DataFrame, works: pd.DataFrame, errors: pd.DataFrame, attempts: pd.DataFrame) -> bytes:
    bio = io.BytesIO()
    with pd.ExcelWriter(bio, engine="openpyxl") as writer:
        summary.to_excel(writer, sheet_name="author_comparison", index=False)
        works.to_excel(writer, sheet_name="works_detail", index=False)
        attempts.to_excel(writer, sheet_name="api_filter_attempts", index=False)
        errors.to_excel(writer, sheet_name="errors", index=False)
    return bio.getvalue()


# -----------------------------
# Streamlit UI
# -----------------------------

st.set_page_config(page_title="OpenAlex ORCID Analyzer — from year", page_icon="📚", layout="wide")
st.title("📚 OpenAlex ORCID Analyzer — from year")
st.caption("CSV com ORCIDs → coleta OpenAlex a partir de um ano inicial → métricas comparativas + diagnóstico de cobertura.")

with st.sidebar:
    st.header("Configurações")
    from_year = st.number_input("Coletar obras publicadas a partir do ano", min_value=1900, max_value=2100, value=2020, step=1)
    mailto = st.text_input("E-mail para polite pool da OpenAlex", value="", help="Recomendado pela OpenAlex.").strip() or None
    api_key = st.text_input("OpenAlex Premium API key, se houver", value="", type="password").strip() or None
    max_works = st.number_input("Máximo de obras por autor", min_value=100, max_value=100000, value=20000, step=100)
    use_select = st.checkbox("Usar select para reduzir resposta da API", value=False, help="Desmarcado é mais pesado, mas reduz risco de campo novo/nested não vir na resposta.")
    st.markdown("---")
    st.write("Coluna recomendada: `ORCID`.")

uploaded = st.file_uploader("Suba o CSV com ORCIDs", type=["csv"])

if uploaded is None:
    st.info("Suba um arquivo CSV para começar.")
    st.stop()

input_df = pd.read_csv(uploaded)
st.subheader("Prévia do CSV")
st.dataframe(input_df.head(30), use_container_width=True)

cols = list(input_df.columns)
likely = [c for c in cols if c.strip().lower() == "orcid"]
default_idx = cols.index(likely[0]) if likely else 0
orcid_col = st.selectbox("Selecione a coluna de ORCID", cols, index=default_idx)

orcids = [normalize_orcid(x) for x in input_df[orcid_col].tolist()]
valid = [o for o in orcids if o]

c1, c2, c3 = st.columns(3)
c1.metric("Linhas", len(input_df))
c2.metric("ORCIDs válidos", len(valid))
c3.metric("ORCIDs inválidos/vazios", len(orcids) - len(valid))

with st.expander("ORCIDs válidos detectados"):
    st.write(valid)

if st.button("Rodar análise OpenAlex", type="primary"):
    progress = st.progress(0)
    status = st.empty()
    summary_df, works_df, errors_df, attempts_df = process_orcids(
        orcids=valid,
        from_year=int(from_year),
        mailto=mailto,
        api_key=api_key,
        max_works_per_author=int(max_works),
        use_select=bool(use_select),
        progress_bar=progress,
        status_box=status,
    )
    status.success("Análise concluída.")

    st.subheader("Tabela comparativa entre autores")
    st.dataframe(summary_df, use_container_width=True)

    st.subheader("Diagnóstico dos filtros usados")
    st.caption("Use esta aba para verificar se algum filtro retornou zero e qual fallback foi escolhido.")
    st.dataframe(attempts_df, use_container_width=True)

    st.subheader("Detalhe por obra")
    st.dataframe(works_df, use_container_width=True)

    st.subheader("Erros")
    if errors_df.empty:
        st.success("Sem erros.")
    else:
        st.dataframe(errors_df, use_container_width=True)

    st.subheader("Downloads")
    xlsx = excel_bytes(summary_df, works_df, errors_df, attempts_df)
    st.download_button(
        "Baixar planilha Excel completa (.xlsx)",
        data=xlsx,
        file_name=f"openalex_orcid_analysis_from_{int(from_year)}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    st.download_button(
        "Baixar tabela comparativa (.csv)",
        data=summary_df.to_csv(index=False).encode("utf-8"),
        file_name=f"openalex_author_comparison_from_{int(from_year)}.csv",
        mime="text/csv",
    )
    st.download_button(
        "Baixar detalhe por obra (.csv)",
        data=works_df.to_csv(index=False).encode("utf-8"),
        file_name=f"openalex_works_detail_from_{int(from_year)}.csv",
        mime="text/csv",
    )

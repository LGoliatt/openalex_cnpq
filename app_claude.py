import streamlit as st
import pandas as pd
import requests
import time
import io
from collections import Counter, defaultdict

st.set_page_config(page_title="OpenAlex ORCID Analyzer", layout="wide")

st.title("📊 OpenAlex ORCID Analyzer")
st.markdown("Faça upload de um CSV com ORCIDs e obtenha métricas detalhadas via OpenAlex API.")

# --- Sidebar config ---
with st.sidebar:
    st.header("⚙️ Configurações")
    cutoff_year = st.number_input("Ano de corte (inclusive até)", min_value=1990, max_value=2030, value=2020, step=1)
    uploaded_file = st.file_uploader("📂 Upload do CSV de ORCIDs", type=["csv"])
    run_btn = st.button("🚀 Executar análise", type="primary", use_container_width=True)
    st.markdown("---")
    st.caption("Dados obtidos via [OpenAlex API](https://openalex.org)")

OPENALEX_BASE = "https://api.openalex.org"
HEADERS = {"User-Agent": "orcid-analyzer/1.0 (mailto:contato@exemplo.com)"}

def fetch_author_by_orcid(orcid: str):
    """Fetch author metadata from OpenAlex by ORCID."""
    url = f"{OPENALEX_BASE}/authors/https://orcid.org/{orcid}"
    r = requests.get(url, headers=HEADERS, timeout=15)
    if r.status_code == 200:
        return r.json()
    return None

def fetch_works(author_id: str, cutoff_year: int, per_page: int = 200):
    """Fetch all works for an author up to cutoff_year using cursor pagination."""
    works = []
    cursor = "*"
    filters = f"author.id:{author_id},publication_year:<={cutoff_year}"
    while True:
        url = (
            f"{OPENALEX_BASE}/works"
            f"?filter={filters}"
            f"&per-page={per_page}"
            f"&cursor={cursor}"
            f"&select=id,title,publication_year,authorships,cited_by_count,"
            f"open_access,primary_location,topics,sustainable_development_goals,"
            f"citation_normalized_percentile,fwci,type"
        )
        r = requests.get(url, headers=HEADERS, timeout=30)
        if r.status_code != 200:
            break
        data = r.json()
        results = data.get("results", [])
        works.extend(results)
        meta = data.get("meta", {})
        next_cursor = meta.get("next_cursor")
        if not next_cursor or len(results) < per_page:
            break
        cursor = next_cursor
        time.sleep(0.1)
    return works

def compute_metrics(author_meta: dict, works: list, orcid: str) -> dict:
    """Compute all requested metrics for one author."""
    name = author_meta.get("display_name", "N/A")
    author_id = author_meta.get("id", "")

    # Basic counts
    n_works = len(works)
    if n_works == 0:
        return {"ORCID": orcid, "Nome": name, "OpenAlex ID": author_id,
                "Artigos (≤ ano corte)": 0,
                **{k: None for k in [
                    "% Primeiro Autor", "% Último Autor", "% Autor Correspondente",
                    "FWCi Médio", "Média Coautores", "Citações Totais", "Fator H",
                    "% Open Access", "Países (count)", "Fields",
                    "SDGs", "SDG Scores Médios",
                    "% Top 10% Citações", "% Top 1% Citações",
                    "Média Percentil Citações"
                ]}}

    # Author position counters
    first_author = 0
    last_author = 0
    corresponding = 0
    coauthor_counts = []
    countries = []

    # Citation / FWCI
    fwci_vals = []
    cited_counts = []
    top10 = 0
    top1 = 0
    percentile_vals = []

    # OA
    oa_count = 0

    # Fields / Topics
    field_counter = Counter()

    # SDGs
    sdg_scores: dict[str, list] = defaultdict(list)

    for w in works:
        authorships = w.get("authorships", [])
        n_coauthors = len(authorships) - 1  # exclude self
        coauthor_counts.append(max(n_coauthors, 0))

        # Find this author's position
        author_pos = None
        for i, a in enumerate(authorships):
            ids = [inst.get("author", {}).get("id", "") for inst in [a]]
            a_orcid = (a.get("author", {}) or {}).get("orcid", "") or ""
            a_id = (a.get("author", {}) or {}).get("id", "") or ""
            if orcid.lower() in a_orcid.lower() or author_id in a_id:
                author_pos = i
                if a.get("is_corresponding"):
                    corresponding += 1
                # Countries
                for inst in a.get("institutions", []):
                    cc = inst.get("country_code")
                    if cc:
                        countries.append(cc)
                break

        if author_pos is not None:
            if author_pos == 0:
                first_author += 1
            if author_pos == len(authorships) - 1 and len(authorships) > 1:
                last_author += 1
        elif authorships:
            # fallback: check by orcid in all
            pass

        # FWCI
        fwci = w.get("fwci")
        if fwci is not None:
            fwci_vals.append(fwci)

        # Citations
        cited = w.get("cited_by_count", 0) or 0
        cited_counts.append(cited)

        # Citation normalized percentile
        cnp = w.get("citation_normalized_percentile") or {}
        if cnp:
            if cnp.get("is_in_top_10_percent"):
                top10 += 1
            if cnp.get("is_in_top_1_percent"):
                top1 += 1
            val = cnp.get("value")
            if val is not None:
                percentile_vals.append(val)

        # OA
        oa = w.get("open_access") or {}
        if oa.get("is_oa"):
            oa_count += 1

        # Topics / Fields
        for topic in w.get("topics", []):
            field = topic.get("field", {})
            fname = field.get("display_name") if field else None
            if fname:
                field_counter[fname] += 1

        # SDGs
        for sdg in w.get("sustainable_development_goals", []):
            sdg_id = sdg.get("display_name") or sdg.get("id", "")
            score = sdg.get("score")
            if sdg_id and score is not None:
                sdg_scores[sdg_id].append(score)

    # H-index
    cited_counts_sorted = sorted(cited_counts, reverse=True)
    h = 0
    for i, c in enumerate(cited_counts_sorted):
        if c >= i + 1:
            h = i + 1
        else:
            break

    # Top fields (top 5)
    top_fields = ", ".join([f"{k} ({v})" for k, v in field_counter.most_common(5)])

    # SDG summary
    sdg_summary = "; ".join([f"{k}: {sum(v)/len(v):.2f}" for k, v in sorted(sdg_scores.items())])
    sdg_names = ", ".join(sorted(sdg_scores.keys()))

    # Country count
    country_counter = Counter(countries)
    country_str = ", ".join([f"{k}({v})" for k, v in country_counter.most_common()])

    return {
        "ORCID": orcid,
        "Nome": name,
        "OpenAlex ID": author_id,
        "Artigos (≤ ano corte)": n_works,
        "% Primeiro Autor": round(100 * first_author / n_works, 1),
        "% Último Autor": round(100 * last_author / n_works, 1),
        "% Autor Correspondente": round(100 * corresponding / n_works, 1),
        "FWCi Médio": round(sum(fwci_vals) / len(fwci_vals), 3) if fwci_vals else None,
        "Média Coautores": round(sum(coauthor_counts) / len(coauthor_counts), 1) if coauthor_counts else 0,
        "Citações Totais": sum(cited_counts),
        "Fator H": h,
        "% Open Access": round(100 * oa_count / n_works, 1),
        "Países (instit.)": country_str,
        "Fields (Top 5)": top_fields,
        "SDGs": sdg_names,
        "SDG Score Médio por SDG": sdg_summary,
        "% Top 10% Citações": round(100 * top10 / n_works, 1),
        "% Top 1% Citações": round(100 * top1 / n_works, 1),
        "Média Percentil Citações": round(sum(percentile_vals) / len(percentile_vals), 3) if percentile_vals else None,
    }


# --- Main logic ---
if uploaded_file and run_btn:
    try:
        df_input = pd.read_csv(uploaded_file)
    except Exception as e:
        st.error(f"Erro ao ler o CSV: {e}")
        st.stop()

    # Find ORCID column (flexible)
    orcid_col = None
    for col in df_input.columns:
        if "orcid" in col.lower():
            orcid_col = col
            break
    if orcid_col is None:
        orcid_col = df_input.columns[0]

    orcids = df_input[orcid_col].dropna().astype(str).str.strip().tolist()
    orcids = [o for o in orcids if o]

    st.info(f"📋 {len(orcids)} ORCIDs encontrados. Coletando dados até **{cutoff_year}**...")

    results = []
    progress = st.progress(0)
    status_box = st.empty()

    for i, orcid in enumerate(orcids):
        status_box.markdown(f"🔍 Processando `{orcid}` ({i+1}/{len(orcids)})…")

        author_meta = fetch_author_by_orcid(orcid)
        if author_meta is None:
            st.warning(f"⚠️ ORCID `{orcid}` não encontrado no OpenAlex. Pulando.")
            progress.progress((i + 1) / len(orcids))
            continue

        author_id = author_meta.get("id", "")
        # Extract short ID for filtering
        author_id_short = author_id.split("/")[-1] if "/" in author_id else author_id

        works = fetch_works(author_id_short, cutoff_year)
        metrics = compute_metrics(author_meta, works, orcid)
        results.append(metrics)

        progress.progress((i + 1) / len(orcids))
        time.sleep(0.1)

    status_box.success("✅ Coleta concluída!")

    if not results:
        st.error("Nenhum dado foi coletado. Verifique os ORCIDs.")
        st.stop()

    df_result = pd.DataFrame(results)
    st.session_state["df_result"] = df_result

if "df_result" in st.session_state:
    df_result = st.session_state["df_result"]

    st.markdown("---")
    st.subheader("📈 Planilha Comparativa")

    # Display with formatting
    numeric_cols = df_result.select_dtypes(include="number").columns.tolist()

    st.dataframe(
        df_result.style.format(
            {c: "{:.1f}" for c in numeric_cols if "%" in c or "Média" in c or "Médio" in c}
        ).background_gradient(
            subset=[c for c in ["Artigos (≤ ano corte)", "Fator H", "Citações Totais"] if c in df_result.columns],
            cmap="Blues"
        ),
        use_container_width=True,
        height=400,
    )

    st.markdown("---")
    st.subheader("💾 Exportar")

    col1, col2 = st.columns(2)

    # CSV download
    csv_buffer = io.StringIO()
    df_result.to_csv(csv_buffer, index=False, encoding="utf-8-sig")
    col1.download_button(
        label="⬇️ Baixar CSV",
        data=csv_buffer.getvalue().encode("utf-8-sig"),
        file_name=f"orcid_analysis_{st.session_state.get('cutoff', 'result')}.csv",
        mime="text/csv",
        use_container_width=True,
    )

    # Excel download
    excel_buffer = io.BytesIO()
    with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
        df_result.to_excel(writer, index=False, sheet_name="Análise ORCID")
    col2.download_button(
        label="⬇️ Baixar Excel",
        data=excel_buffer.getvalue(),
        file_name="orcid_analysis.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )

    # Per-author detail
    st.markdown("---")
    st.subheader("🔎 Detalhe por Autor")
    if "Nome" in df_result.columns:
        author_names = df_result["Nome"].tolist()
        selected = st.selectbox("Selecione um autor:", author_names)
        row = df_result[df_result["Nome"] == selected].iloc[0]
        col_a, col_b = st.columns(2)
        half = len(row) // 2
        for j, (k, v) in enumerate(row.items()):
            target = col_a if j < half else col_b
            target.metric(label=k, value=str(v) if v is not None else "—")

elif not uploaded_file:
    st.info("👈 Faça upload de um CSV com uma coluna `ORCID` e clique em **Executar análise**.")
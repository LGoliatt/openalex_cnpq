"""
OpenAlex Author Analytics Dashboard
Streamlit app para analisar autores via ORCID usando a API OpenAlex
Dados a partir de um ano determinado (ex: 2020)
"""

import streamlit as st
import pandas as pd
import requests
import time
from collections import Counter, defaultdict
from datetime import datetime
import io

# =============================================================================
# CONFIGURAÇÕES
# =============================================================================

BASE_URL = "https://api.openalex.org"
PER_PAGE = 200  # Máximo permitido pela API
RATE_LIMIT_DELAY = 0.15  # Segundos entre requisições (polite pool)

st.set_page_config(
    page_title="OpenAlex Author Analytics",
    page_icon="📊",
    layout="wide",
)

# =============================================================================
# FUNÇÕES DE API
# =============================================================================

def get_author_by_orcid(orcid: str):
    """Busca informações do autor pelo ORCID."""
    url = f"{BASE_URL}/authors/https://orcid.org/{orcid}"
    try:
        resp = requests.get(url, timeout=30)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.RequestException as e:
        st.error(f"Erro ao buscar autor {orcid}: {e}")
        return None


def fetch_all_works(orcid: str, min_year: int, api_key: str = None):
    """
    Busca TODOS os works de um autor a partir do ano mínimo,
    usando paginação por cursor.
    """
    works = []
    cursor = "*"

    # Filtro: a partir do ano mínimo até o ano atual
    current_year = datetime.now().year
    filter_str = f"author.orcid:https://orcid.org/{orcid},from_publication_date:{min_year}-01-01,to_publication_date:{current_year}-12-31"

    params = {
        "filter": filter_str,
        "per-page": PER_PAGE,
        "cursor": cursor,
    }
    if api_key:
        params["api_key"] = api_key

    while cursor:
        try:
            resp = requests.get(f"{BASE_URL}/works", params=params, timeout=60)
            resp.raise_for_status()
            data = resp.json()

            page_works = data.get("results", [])
            works.extend(page_works)

            # Próxima página
            meta = data.get("meta", {})
            next_cursor = meta.get("next_cursor")
            if next_cursor and next_cursor != cursor and len(page_works) == PER_PAGE:
                cursor = next_cursor
                params["cursor"] = cursor
                time.sleep(RATE_LIMIT_DELAY)
            else:
                break

        except requests.exceptions.RequestException as e:
            st.error(f"Erro na paginação de works para {orcid}: {e}")
            break

    return works


# =============================================================================
# FUNÇÕES DE CÁLCULO DE MÉTRICAS
# =============================================================================

def calculate_h_index(citations_list):
    """Calcula o fator H a partir de uma lista de contagens de citações."""
    if not citations_list:
        return 0
    sorted_cits = sorted(citations_list, reverse=True)
    h = 0
    for i, c in enumerate(sorted_cits, 1):
        if c >= i:
            h = i
        else:
            break
    return h


def extract_author_position(work, target_orcid: str):
    """
    Determina a posição do autor no trabalho.
    Retorna: 'first', 'last', 'middle', ou None se não encontrado.
    """
    authorships = work.get("authorships", [])
    if not authorships:
        return None

    target_idx = None
    for idx, auth in enumerate(authorships):
        author_info = auth.get("author", {})
        orcid = author_info.get("orcid", "")
        if orcid and f"https://orcid.org/{target_orcid}" in orcid:
            target_idx = idx
            break

    if target_idx is None:
        return None

    n_authors = len(authorships)
    if n_authors == 1:
        return "first"
    if target_idx == 0:
        return "first"
    if target_idx == n_authors - 1:
        return "last"
    return "middle"


def is_corresponding_author(work, target_orcid: str):
    """
    Verifica se o autor é corresponding author usando o campo
    authorships.is_corresponding do OpenAlex.
    """
    authorships = work.get("authorships", [])
    for auth in authorships:
        author_info = auth.get("author", {})
        orcid = author_info.get("orcid", "")
        if orcid and f"https://orcid.org/{target_orcid}" in orcid:
            return auth.get("is_corresponding", False)
    return False


def analyze_author(orcid: str, min_year: int, api_key: str = None):
    """
    Analisa um autor e retorna dicionário com todas as métricas.
    """
    # 1. Buscar perfil do autor
    author_data = get_author_by_orcid(orcid)
    if not author_data:
        return {
            "ORCID": orcid,
            "Nome": "NÃO ENCONTRADO",
            "Número de Artigos": 0,
            "% Primeiro Autor": 0.0,
            "% Último Autor": 0.0,
            "FWCI Médio": 0.0,
            "Número Médio de Coautores": 0.0,
            "Fields": "",
            "SDGs": "",
            "Número de Citações (total)": 0,
            "Fator H": 0,
            "% Open Access": 0.0,
            "Número de Países (institutions.country_code)": 0,
            "% Corresponding Author": 0.0,
            "% Top 10% Citations": 0.0,
            "% Top 1% Citations": 0.0,
            "Média Citation Normalized Percentile": 0.0,
            "SDGs IDs": "",
            "SDGs Score Médio por SDG": "",
        }

    author_name = author_data.get("display_name", "Desconhecido")

    # 2. Buscar todos os works a partir do ano mínimo
    works = fetch_all_works(orcid, min_year, api_key)

    if not works:
        return {
            "ORCID": orcid,
            "Nome": author_name,
            "Número de Artigos": 0,
            "% Primeiro Autor": 0.0,
            "% Último Autor": 0.0,
            "FWCI Médio": 0.0,
            "Número Médio de Coautores": 0.0,
            "Fields": "",
            "SDGs": "",
            "Número de Citações (total)": 0,
            "Fator H": 0,
            "% Open Access": 0.0,
            "Número de Países (institutions.country_code)": 0,
            "% Corresponding Author": 0.0,
            "% Top 10% Citations": 0.0,
            "% Top 1% Citations": 0.0,
            "Média Citation Normalized Percentile": 0.0,
            "SDGs IDs": "",
            "SDGs Score Médio por SDG": "",
        }

    # 3. Calcular métricas
    n_articles = len(works)

    # Posições de autoria
    first_count = 0
    last_count = 0
    corresponding_count = 0

    # Métricas de citação
    total_citations = 0
    fwci_values = []
    citations_list = []  # Para fator H
    top10_count = 0
    top1_count = 0
    cnp_values = []

    # Coautores
    total_coauthors = 0

    # Open Access
    oa_count = 0

    # Fields e SDGs
    all_fields = Counter()
    all_sdgs = Counter()
    sdg_scores = defaultdict(list)
    sdg_ids_set = set()

    # Países
    all_countries = set()

    for work in works:
        # --- Autoria ---
        pos = extract_author_position(work, orcid)
        if pos == "first":
            first_count += 1
        elif pos == "last":
            last_count += 1

        if is_corresponding_author(work, orcid):
            corresponding_count += 1

        # --- Coautores ---
        authorships = work.get("authorships", [])
        n_coauthors = max(0, len(authorships) - 1)  # Excluir o próprio autor
        total_coauthors += n_coauthors

        # --- Citações ---
        cited_by = work.get("cited_by_count", 0) or 0
        total_citations += cited_by
        citations_list.append(cited_by)

        # FWCI
        fwci = work.get("fwci")
        if fwci is not None:
            fwci_values.append(fwci)

        # Citation Normalized Percentile
        cnp = work.get("citation_normalized_percentile", {}) or {}
        if cnp:
            is_top10 = cnp.get("is_in_top_10_percent", False)
            is_top1 = cnp.get("is_in_top_1_percent", False)
            cnp_value = cnp.get("value")
            if is_top10:
                top10_count += 1
            if is_top1:
                top1_count += 1
            if cnp_value is not None:
                cnp_values.append(cnp_value)

        # --- Open Access ---
        oa_info = work.get("open_access", {}) or {}
        if oa_info.get("is_oa", False):
            oa_count += 1

        # --- Fields (topics) ---
        topics = work.get("topics", []) or []
        for topic in topics:
            field = topic.get("field", {})
            if field:
                field_name = field.get("display_name", "")
                if field_name:
                    all_fields[field_name] += 1

        # --- SDGs ---
        sdgs = work.get("sustainable_development_goals", []) or []
        for sdg in sdgs:
            sdg_id = sdg.get("id", "")
            sdg_name = sdg.get("display_name", "")
            sdg_score = sdg.get("score")
            if sdg_id:
                sdg_ids_set.add(sdg_id)
                all_sdgs[sdg_name or sdg_id] += 1
                if sdg_score is not None:
                    sdg_scores[sdg_name or sdg_id].append(sdg_score)

        # --- Países das instituições ---
        for auth in authorships:
            institutions = auth.get("institutions", []) or []
            for inst in institutions:
                country = inst.get("country_code", "")
                if country:
                    all_countries.add(country)

    # 4. Consolidar métricas
    pct_first = (first_count / n_articles * 100) if n_articles > 0 else 0
    pct_last = (last_count / n_articles * 100) if n_articles > 0 else 0
    avg_fwci = sum(fwci_values) / len(fwci_values) if fwci_values else 0
    avg_coauthors = total_coauthors / n_articles if n_articles > 0 else 0
    pct_oa = (oa_count / n_articles * 100) if n_articles > 0 else 0
    pct_corresponding = (corresponding_count / n_articles * 100) if n_articles > 0 else 0
    pct_top10 = (top10_count / n_articles * 100) if n_articles > 0 else 0
    pct_top1 = (top1_count / n_articles * 100) if n_articles > 0 else 0
    avg_cnp = sum(cnp_values) / len(cnp_values) if cnp_values else 0
    h_index = calculate_h_index(citations_list)

    # Fields mais comuns
    top_fields = [f"{f} ({c})" for f, c in all_fields.most_common(5)]
    fields_str = "; ".join(top_fields)

    # SDGs
    top_sdgs = [f"{s} ({c})" for s, c in all_sdgs.most_common(5)]
    sdgs_str = "; ".join(top_sdgs)

    # SDG scores médios
    sdg_score_avg = {}
    for sdg_name, scores in sdg_scores.items():
        sdg_score_avg[sdg_name] = sum(scores) / len(scores)
    sdg_score_str = "; ".join([f"{k}: {v:.2f}" for k, v in sdg_score_avg.items()])

    return {
        "ORCID": orcid,
        "Nome": author_name,
        "Número de Artigos": n_articles,
        "% Primeiro Autor": round(pct_first, 2),
        "% Último Autor": round(pct_last, 2),
        "FWCI Médio": round(avg_fwci, 4),
        "Número Médio de Coautores": round(avg_coauthors, 2),
        "Fields": fields_str,
        "SDGs": sdgs_str,
        "Número de Citações (total)": total_citations,
        "Fator H": h_index,
        "% Open Access": round(pct_oa, 2),
        "Número de Países (institutions.country_code)": len(all_countries),
        "% Corresponding Author": round(pct_corresponding, 2),
        "% Top 10% Citations": round(pct_top10, 2),
        "% Top 1% Citations": round(pct_top1, 2),
        "Média Citation Normalized Percentile": round(avg_cnp, 4),
        "SDGs IDs": ", ".join(sorted(sdg_ids_set)),
        "SDGs Score Médio por SDG": sdg_score_str,
    }


# =============================================================================
# STREAMLIT UI
# =============================================================================

st.title("📊 OpenAlex Author Analytics Dashboard")
st.markdown("""
Este aplicativo analisa pesquisadores a partir de seus ORCIDs usando a API **OpenAlex**.
Carregue um CSV com uma coluna `ORCID`, defina o ano de início e obtenha métricas comparativas detalhadas.

**Dados coletados:** a partir do ano definido até o presente.
""")

# Sidebar
with st.sidebar:
    st.header("⚙️ Configurações")

    min_year = st.number_input(
        "Ano de início (inclusive)",
        min_value=1900,
        max_value=datetime.now().year,
        value=2020,
        step=1,
        help="Buscar publicações a partir deste ano (inclusive). Ex: 2020 = artigos de 2020 até hoje."
    )

    api_key = st.text_input(
        "Chave API OpenAlex (opcional)",
        type="password",
        help="Aumenta os limites de requisição. Obtenha gratuitamente em https://openalex.org/settings/api"
    )

    st.markdown("---")
    st.markdown("""
    **📋 Formato do CSV:**
    ```csv
    ORCID
    0000-0002-4066-080X
    0000-0002-8860-1286
    ```
    """)

# Upload
uploaded_file = st.file_uploader("📁 Carregue o CSV com os ORCIDs", type=["csv"])

if uploaded_file is not None:
    try:
        df_input = pd.read_csv(uploaded_file)
        if "ORCID" not in df_input.columns:
            st.error("❌ O CSV deve conter uma coluna chamada `ORCID`")
            st.stop()

        orcids = df_input["ORCID"].dropna().astype(str).str.strip().tolist()
        orcids = [o for o in orcids if o]  # Remover vazios

        st.success(f"✅ {len(orcids)} ORCID(s) carregado(s)")
        st.dataframe(df_input, use_container_width=True)

        if st.button("🚀 Iniciar Análise", type="primary", use_container_width=True):

            progress_bar = st.progress(0)
            status_text = st.empty()

            results = []

            for i, orcid in enumerate(orcids):
                progress = (i) / len(orcids)
                progress_bar.progress(progress)
                status_text.text(f"⏳ Analisando {i+1}/{len(orcids)}: {orcid} ...")

                metrics = analyze_author(orcid, int(min_year), api_key if api_key else None)
                if metrics:
                    results.append(metrics)

                time.sleep(0.5)  # Respeitar rate limit

            progress_bar.progress(1.0)
            status_text.text("✅ Análise concluída!")

            if results:
                df_results = pd.DataFrame(results)

                # Reordenar colunas para melhor visualização
                col_order = [
                    "Nome", "ORCID", "Número de Artigos", "Número de Citações (total)",
                    "Fator H", "FWCI Médio", "Número Médio de Coautores",
                    "% Primeiro Autor", "% Último Autor", "% Corresponding Author",
                    "% Open Access", "% Top 10% Citations", "% Top 1% Citations",
                    "Média Citation Normalized Percentile",
                    "Fields", "SDGs", "SDGs IDs", "SDGs Score Médio por SDG",
                    "Número de Países (institutions.country_code)",
                ]
                df_results = df_results[[c for c in col_order if c in df_results.columns]]

                st.subheader("📈 Resultados Comparativos")
                st.dataframe(df_results, use_container_width=True)

                # Download
                csv_buffer = io.StringIO()
                df_results.to_csv(csv_buffer, index=False, encoding="utf-8-sig")
                csv_bytes = csv_buffer.getvalue().encode("utf-8-sig")

                st.download_button(
                    label="💾 Baixar Resultados (CSV)",
                    data=csv_bytes,
                    file_name=f"openalex_analytics_desde_{min_year}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

                # Estatísticas resumidas
                st.subheader("📊 Resumo Estatístico")
                numeric_cols = df_results.select_dtypes(include=["number"]).columns
                st.dataframe(df_results[numeric_cols].describe().T, use_container_width=True)

                # Gráfico comparativo simples
                st.subheader("📉 Comparação Visual")
                chart_metric = st.selectbox(
                    "Escolha a métrica para comparar:",
                    ["Número de Artigos", "Número de Citações (total)", "Fator H", "FWCI Médio", "% Open Access"]
                )

                chart_data = df_results.set_index("Nome")[chart_metric].sort_values(ascending=True)
                st.bar_chart(chart_data)

            else:
                st.warning("⚠️ Nenhum resultado encontrado para os ORCIDs fornecidos.")

    except Exception as e:
        st.error(f"❌ Erro ao processar o arquivo: {e}")
else:
    st.info("👆 Carregue um arquivo CSV para começar.")

# Footer
st.markdown("---")
st.markdown("""
<small>Dados obtidos da <a href="https://openalex.org/">OpenAlex API</a>. 
Rate limits aplicados. Para uso intensivo, considere obter uma chave API gratuita.</small>
""", unsafe_allow_html=True)
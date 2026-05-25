import streamlit as st
import pandas as pd
import requests
import time
import json
from collections import defaultdict

# Configurações da API OpenAlex
BASE_URL = "https://api.openalex.org"
HEADERS = {"User-Agent": "OpenAlex-Streamlit-Analyzer/1.0 (contato@seuemail.com)"}

def fetch_author_by_orcid(orcid: str) -> dict | None:
    """Busca o autor no OpenAlex pelo ORCID."""
    url = f"{BASE_URL}/authors?filter=orcid:{orcid}"
    try:
        res = requests.get(url, headers=HEADERS, timeout=10)
        res.raise_for_status()
        data = res.json()
        if data.get("results"):
            return data["results"][0]
    except requests.RequestException as e:
        st.warning(f"⚠️ Erro de rede ao buscar ORCID {orcid}: {e}")
    return None

def fetch_author_works(author_id: str, start_year: int) -> list:
    """Busca todas as obras do autor a partir do ano inicial, usando paginação por cursor."""
    works = []
    cursor = "*"
    while cursor:
        url = f"{BASE_URL}/works?filter=author.id:{author_id},publication_year:>={start_year}&cursor={cursor}&per_page=200"
        try:
            res = requests.get(url, headers=HEADERS, timeout=15)
            res.raise_for_status()
            data = res.json()
            works.extend(data.get("results", []))
            cursor = data.get("meta", {}).get("next_cursor")
            time.sleep(0.15)  # Delay de cortesia para evitar bloqueio por rate limit
        except requests.RequestException as e:
            st.error(f"❌ Erro ao buscar obras para {author_id}: {e}")
            break
    return works

def calculate_h_index(citations: list[int]) -> int:
    """Calcula o índice h a partir de uma lista de citações."""
    citations.sort(reverse=True)
    h = 0
    for i, c in enumerate(citations):
        if c >= i + 1:
            h = i + 1
        else:
            break
    return h

def process_author(orcid: str, author_data: dict, works: list) -> dict:
    """Calcula todas as métricas solicitadas para um autor."""
    total = len(works)
    base = {"ORCID": orcid, "Nome": author_data.get("display_name", "Desconhecido"), "Numero_Artigos": total}
    if total == 0:
        return {**base, "Pct_Primeiro_Autor": 0, "Pct_Ultimo_Autor": 0, "Media_Coautores": 0, 
                "Media_Normalized_Percentile": 0, "Media_FWCI_Proxy": 0, "Total_Citacoes": 0, 
                "Fator_H": 0, "Pct_Open_Access": 0, "Num_Paises_Instituicoes": 0, 
                "Pct_Corresponding_Author": 0, "Pct_Top_10_Percent": 0, "Pct_Top_1_Percent": 0, 
                "Fields": "", "SDG_IDs": "", "SDG_Scores_Por_ID": "{}"}

    citations = [w.get("cited_by_count", 0) for w in works]
    percentiles = [w.get("citation_normalized_percentile", {}).get("value") 
                   for w in works if w.get("citation_normalized_percentile", {}).get("value") is not None]

    first_auth = last_auth = corresponding_auth = total_authorships = 0
    coauthors_sum = oa_count = top10_count = top1_count = 0
    countries = set()
    fields = set()
    sdg_ids = set()
    sdg_scores = defaultdict(list)

    for w in works:
        # Open Access
        if w.get("open_access", {}).get("is_oa"):
            oa_count += 1

        # Percentis
        pn = w.get("citation_normalized_percentile", {})
        if pn.get("is_in_top_10_percent"): top10_count += 1
        if pn.get("is_in_top_1_percent"): top1_count += 1

        # Authorships
        authorships = w.get("authorships", [])
        total_authorships += len(authorships)
        coauthors_sum += len(authorships)

        is_corr_in_work = False
        for a in authorships:
            pos = a.get("author_position")
            if pos == "first": first_auth += 1
            if pos == "last": last_auth += 1
            if a.get("is_corresponding"): 
                corresponding_auth += 1
                is_corr_in_work = True
            for inst in a.get("institutions", []):
                cc = inst.get("country_code")
                if cc: countries.add(cc)

        # Topics/Fields (OpenAlex usa 'topics' com 'field.display_name')
        for t in w.get("topics", []):
            f = t.get("field", {}).get("display_name") or t.get("subfield", {}).get("display_name") or t.get("display_name")
            if f: fields.add(f)

        # SDGs
        for s in w.get("sustainable_development_goals", []):
            sid = s.get("id")
            score = s.get("score")
            if sid:
                sdg_ids.add(sid)
                if score is not None:
                    sdg_scores[sid].append(score)

    # Cálculos finais
    h_index = calculate_h_index(citations)
    mean_percentile = sum(percentiles) / len(percentiles) if percentiles else 0.0
    mean_coauthors = coauthors_sum / total if total > 0 else 0.0
    avg_sdg_scores = {k: round(sum(v)/len(v), 3) for k, v in sdg_scores.items() if v}

    # NOTA: OpenAlex NÃO fornece FWCI nativamente. Usamos o percentile normalizado / 100 como proxy de impacto relativo.
    fwci_proxy = round(mean_percentile / 100, 3)

    return {
        "ORCID": orcid,
        "Nome": author_data.get("display_name", "Desconhecido"),
        "Numero_Artigos": total,
        "Pct_Primeiro_Autor": round(first_auth / total, 4),
        "Pct_Ultimo_Autor": round(last_auth / total, 4),
        "Media_Coautores": round(mean_coauthors, 2),
        "Media_Normalized_Percentile": round(mean_percentile, 2),
        "Media_FWCI_Proxy": fwci_proxy,
        "Total_Citacoes": sum(citations),
        "Fator_H": h_index,
        "Pct_Open_Access": round(oa_count / total, 4),
        "Num_Paises_Instituicoes": len(countries),
        "Pct_Corresponding_Author": round(corresponding_auth / total, 4),
        "Pct_Top_10_Percent": round(top10_count / total, 4),
        "Pct_Top_1_Percent": round(top1_count / total, 4),
        "Fields": ", ".join(sorted(fields)),
        "SDG_IDs": ", ".join(sorted(sdg_ids)),
        "SDG_Scores_Por_ID": json.dumps(avg_sdg_scores, ensure_ascii=False)
    }

def main():
    st.set_page_config(page_title="OpenAlex ORCID Analyzer", layout="wide")
    st.title("📊 Análise Comparativa de Autores (ORCID → OpenAlex)")
    st.markdown("""
    **Instruções:**
    1. Faça upload de um CSV contendo uma coluna chamada `ORCID`.
    2. Defina o ano inicial para coleta de artigos (ex: 2020).
    3. Aguarde o processamento. Ao final, visualize a tabela e baixe os resultados.
    
    ⚠️ **Nota sobre FWCI:** A API OpenAlex não disponibiliza nativamente a métrica *Field-Weighted Citation Impact (FWCI)*. 
    Para manter a continuidade da análise, a coluna `Media_FWCI_Proxy` foi calculada como `Media_Normalized_Percentile / 100`, 
    servindo como proxy estatisticamente correlacionado ao impacto de citação normalizado por área.
    """)

    uploaded_file = st.file_uploader("📁 Upload do CSV com ORCIDs", type=["csv"])
    start_year = st.number_input("📅 Ano inicial (inclusive) para coleta de artigos", min_value=1900, max_value=2026, value=2020)

    if uploaded_file and start_year:
        try:
            df_orcid = pd.read_csv(uploaded_file)
        except Exception as e:
            st.error(f"❌ Erro ao ler o CSV: {e}")
            return

        if "ORCID" not in df_orcid.columns:
            st.error("❌ O CSV deve conter obrigatoriamente uma coluna chamada `ORCID`.")
            return

        orcids = df_orcid["ORCID"].dropna().astype(str).str.strip().unique().tolist()
        st.info(f"🔍 Encontrados `{len(orcids)}` ORCIDs únicos. Iniciando coleta na API OpenAlex...")

        progress_bar = st.progress(0)
        status_text = st.empty()
        results = []

        for i, orcid in enumerate(orcids):
            status_text.text(f"⏳ Processando {i+1}/{len(orcids)}: `{orcid}`")
            author_data = fetch_author_by_orcid(orcid)
            
            if not author_data:
                st.warning(f"⚠️ ORCID `{orcid}` não encontrado ou inválido no OpenAlex.")
                results.append({"ORCID": orcid, "Nome": "Não encontrado", "Numero_Artigos": 0})
                progress_bar.progress((i + 1) / len(orcids))
                continue

            author_id = author_data["id"]
            works = fetch_author_works(author_id, start_year)

            if not works:
                st.warning(f"⚠️ Nenhum artigo encontrado para `{orcid}` a partir de {start_year}.")
                results.append({"ORCID": orcid, "Nome": author_data.get("display_name", ""), "Numero_Artigos": 0})
                progress_bar.progress((i + 1) / len(orcids))
                continue

            results.append(process_author(orcid, author_data, works))
            progress_bar.progress((i + 1) / len(orcids))

        status_text.text("✅ Processamento concluído!")
        df_results = pd.DataFrame(results)

        # Formatação para exibição (mantém floats originais para o download)
        df_display = df_results.copy()
        pct_cols = ["Pct_Primeiro_Autor", "Pct_Ultimo_Autor", "Pct_Open_Access", 
                    "Pct_Corresponding_Author", "Pct_Top_10_Percent", "Pct_Top_1_Percent"]
        for c in pct_cols:
            if c in df_display.columns:
                df_display[c] = df_display[c].apply(lambda x: f"{x*100:.1f}%" if pd.notnull(x) else "0.0%")

        st.subheader("📋 Tabela Comparativa")
        st.dataframe(df_display, use_container_width=True, hide_index=True)

        # Download
        csv_data = df_results.to_csv(index=False).encode("utf-8")
        st.download_button(
            label="💾 Baixar Resultados em CSV (Valores numéricos originais)",
            data=csv_data,
            file_name="openalex_orcid_analysis.csv",
            mime="text/csv",
        )

if __name__ == "__main__":
    main()
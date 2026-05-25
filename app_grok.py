import streamlit as st
import pandas as pd
import requests
import time
from datetime import datetime
from collections import defaultdict, Counter
import json
import io

st.set_page_config(page_title="Análise ORCID - OpenAlex", layout="wide")
st.title("📊 Análise Comparativa de Pesquisadores via ORCID + OpenAlex")

st.markdown("**Upload de CSV com coluna `ORCID` → Coleta de dados a partir de um ano → Métricas detalhadas**")

# ===================== FUNÇÕES =====================

def fetch_works_for_orcid(orcid: str, min_year: int):
    works = []
    cursor = "*"
    url = "https://api.openalex.org/works"
    
    filter_str = f"authorships.author.orcid:{orcid},publication_year:>={min_year}"
    
    params = {
        "filter": filter_str,
        "per_page": 200,
        "cursor": cursor,
        "select": "id,title,publication_year,authorships,cited_by_count,fwci,"
                  "citation_normalized_percentile,is_oa,sustainable_development_goals,concepts"
    }
    
    while True:
        try:
            r = requests.get(url, params=params, timeout=20)
            if r.status_code != 200:
                st.warning(f"Erro {r.status_code} para {orcid}")
                break
            
            data = r.json()
            batch = data.get("results", [])
            works.extend(batch)
            
            next_cursor = data.get("meta", {}).get("next_cursor")
            if not next_cursor or len(batch) == 0:
                break
                
            params["cursor"] = next_cursor
            time.sleep(0.25)  # gentileza com a API
            
        except Exception as e:
            st.error(f"Erro na requisição: {e}")
            break
    
    return works


def calculate_h_index(citations_list):
    """Calcula h-index a partir de lista de citações"""
    citations = sorted(citations_list, reverse=True)
    h = 0
    for i, cit in enumerate(citations):
        if cit >= i + 1:
            h = i + 1
        else:
            break
    return h


def process_author(orcid: str, works: list):
    if not works:
        return {"ORCID": orcid, "Nome": "Não encontrado", "Total_Artigos": 0}
    
    # Nome
    name = works[0]["authorships"][0]["author"].get("display_name", orcid)
    
    citations_list = []
    first_author = 0
    last_author = 0
    corresponding = 0
    oa_count = 0
    fwci_sum = 0
    fwci_n = 0
    coauthors = []
    top10 = 0
    top1 = 0
    percentile_sum = 0
    percentile_n = 0
    countries = Counter()
    sdg_scores = defaultdict(list)
    fields = Counter()
    
    for w in works:
        authorships = w.get("authorships", [])
        if not authorships:
            continue
            
        # Encontra o autor atual
        author_match = None
        pos = -1
        for idx, a in enumerate(authorships):
            a_orcid = a.get("author", {}).get("orcid", "")
            if orcid in a_orcid or a_orcid.endswith(orcid):
                author_match = a
                pos = idx
                break
        
        if not author_match:
            continue
        
        n_authors = len(authorships)
        coauthors.append(n_authors)
        
        # Posição
        if pos == 0:
            first_author += 1
        if pos == n_authors - 1:
            last_author += 1
        if author_match.get("is_corresponding", False):
            corresponding += 1
        
        # Open Access
        if w.get("is_oa") or w.get("open_access", {}).get("is_oa"):
            oa_count += 1
        
        # FWCI
        fwci = w.get("fwci")
        if isinstance(fwci, (int, float)):
            fwci_sum += fwci
            fwci_n += 1
        
        # Percentiles
        cnp = w.get("citation_normalized_percentile", {})
        if isinstance(cnp, dict):
            val = cnp.get("value")
            if isinstance(val, (int, float)):
                percentile_sum += val
                percentile_n += 1
            if cnp.get("is_in_top_10_percent"):
                top10 += 1
            if cnp.get("is_in_top_1_percent"):
                top1 += 1
        
        citations_list.append(w.get("cited_by_count", 0))
        
        # Instituições / Países
        for inst in author_match.get("institutions", []):
            if inst.get("country_code"):
                countries[inst["country_code"]] += 1
        
        # SDGs
        for sdg in w.get("sustainable_development_goals", []):
            sid = sdg.get("id", "").split("/")[-1]
            score = sdg.get("score")
            if sid and score is not None:
                sdg_scores[sid].append(score)
        
        # Fields (Concepts nível 0)
        for concept in w.get("concepts", []):
            if concept.get("level") == 0:
                fields[concept.get("display_name")] += 1
    
    total = len(works)
    
    metrics = {
        "ORCID": orcid,
        "Nome": name,
        "Total_Artigos": total,
        "%_Primeiro_Autor": round(first_author / total * 100, 2) if total else 0,
        "%_Ultimo_Autor": round(last_author / total * 100, 2) if total else 0,
        "%_Corresponding": round(corresponding / total * 100, 2) if total else 0,
        "Total_Citações": sum(citations_list),
        "h_index": calculate_h_index(citations_list),
        "FWCI_Médio": round(fwci_sum / fwci_n, 3) if fwci_n else None,
        "Coautores_Médio": round(sum(coauthors) / len(coauthors), 2) if coauthors else 0,
        "%_Open_Access": round(oa_count / total * 100, 2) if total else 0,
        "%_Top_10%": round(top10 / total * 100, 2) if total else 0,
        "%_Top_1%": round(top1 / total * 100, 2) if total else 0,
        "Percentile_Médio": round(percentile_sum / percentile_n, 2) if percentile_n else None,
        "Países": ", ".join([f"{k}({v})" for k, v in countries.most_common(4)]),
        "Principais_Fields": ", ".join([f"{k}({v})" for k, v in fields.most_common(5)]),
        "SDGs": json.dumps({k: round(sum(v)/len(v), 3) for k, v in sdg_scores.items()}, ensure_ascii=False)
    }
    
    return metrics


# ===================== INTERFACE =====================

uploaded_file = st.file_uploader("📁 Upload CSV com ORCIDs (coluna 'ORCID')", type=["csv"])

if uploaded_file:
    df_input = pd.read_csv(uploaded_file)
    st.success(f"✅ {len(df_input)} ORCIDs carregados")
    
    min_year = st.number_input("Ano inicial (a partir de)", 
                               min_value=1950, 
                               max_value=datetime.now().year, 
                               value=2020)
    
    if st.button("🚀 Iniciar Análise Completa", type="primary"):
        results = []
        progress_bar = st.progress(0)
        status = st.empty()
        
        for i, row in df_input.iterrows():
            orcid_raw = str(row["ORCID"]).strip().replace("https://orcid.org/", "").replace("-", "")
            status.text(f"Processando {i+1}/{len(df_input)} → {orcid_raw}")
            
            works = fetch_works_for_orcid(orcid_raw, min_year)
            metrics = process_author(orcid_raw, works)
            results.append(metrics)
            
            progress_bar.progress((i + 1) / len(df_input))
            time.sleep(0.1)
        
        final_df = pd.DataFrame(results)
        
        st.success("✅ Análise concluída!")
        st.subheader("📋 Tabela Comparativa")
        st.dataframe(final_df, use_container_width=True, height=600)
        
        # Downloads
        col1, col2 = st.columns(2)
        with col1:
            csv_bytes = final_df.to_csv(index=False).encode()
            st.download_button("📥 Baixar CSV", csv_bytes, f"analise_orcid_{min_year}.csv", "text/csv")
        
        with col2:
            buffer = io.BytesIO()
            with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
                final_df.to_excel(writer, index=False)
            st.download_button("📥 Baixar Excel", buffer.getvalue(), 
                             f"analise_orcid_{min_year}.xlsx", 
                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        
        st.subheader("📈 Resumo")
        st.write(f"**Total de autores:** {len(final_df)}")
        st.write(f"**Total de artigos analisados:** {final_df['Total_Artigos'].sum()}")
        
else:
    st.info("Faça upload do arquivo CSV com a coluna **ORCID**.")

st.caption("Powered by OpenAlex API • Gentileza com a API (delay incluído)")
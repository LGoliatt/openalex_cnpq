import streamlit as st
import pandas as pd
import requests
import time

# Configuração da página
st.set_page_config(page_title="OpenAlex Scholar Analytics", layout="wide")

def get_openalex_data(orcid, start_year, email):
    """Busca dados de um autor e seus trabalhos no OpenAlex."""
    base_url = "https://api.openalex.org/works"
    # O e-mail nos coloca na 'polite pool' do OpenAlex (mais rápido e estável)
    headers = {"User-Agent": f"StreamlitApp/1.0 (mailto:{email})"}
    
    params = {
        "filter": f"author.orcid:{orcid},publication_year:>{start_year-1}",
        "per_page": 200,
        "mailto": email
    }
    
    try:
        response = requests.get(base_url, params=params, headers=headers)
        if response.status_code != 200:
            return None
        return response.json().get('results', [])
    except Exception as e:
        st.error(f"Erro ao buscar ORCID {orcid}: {e}")
        return None

def process_metrics(works, orcid_target):
    if not works:
        return None
    
    total_works = len(works)
    first_author_count = 0
    last_author_count = 0
    corresponding_count = 0
    total_coauthors = 0
    total_citations = 0
    oa_count = 0
    
    # Percentis e FWCI (OpenAlex usa citation_normalized_percentile)
    top_10_count = 0
    top_1_count = 0
    percentile_values = []
    
    countries = set()
    sdg_scores = {} # Para calcular média por SDG
    sdg_counts = {}
    all_sdgs = set()
    all_fields = set()

    for work in works:
        # 1. Autoria e Posição
        authorships = work.get('authorships', [])
        total_coauthors += len(authorships)
        
        for auth in authorships:
            # Verifica se é o autor alvo (via ORCID ou ID)
            if orcid_target in str(auth.get('author', {}).get('orcid', '')):
                if auth.get('author_position') == 'first': first_author_count += 1
                if auth.get('author_position') == 'last': last_author_count += 1
                if auth.get('is_corresponding'): corresponding_count += 1
                
                # Países das instituições do autor
                for inst in auth.get('institutions', []):
                    if inst.get('country_code'):
                        countries.add(inst.get('country_code'))

        # 2. Citações e Impacto
        total_citations += work.get('cited_by_count', 0)
        
        perc_data = work.get('citation_normalized_percentile', {})
        if perc_data:
            val = perc_data.get('value')
            if val is not None:
                percentile_values.append(val)
                if val >= 90: top_10_count += 1 # OpenAlex: higher is better
                if val >= 99: top_1_count += 1

        # 3. Open Access
        if work.get('open_access', {}).get('is_oa'):
            oa_count += 1

        # 4. SDGs
        for sdg in work.get('sustainable_development_goals', []):
            sdg_id = sdg.get('display_name')
            score = sdg.get('score', 0)
            all_sdgs.add(sdg_id)
            sdg_scores[sdg_id] = sdg_scores.get(sdg_id, 0) + score
            sdg_counts[sdg_id] = sdg_counts.get(sdg_id, 0) + 1

        # 5. Fields (Tópicos)
        for topic in work.get('topics', []):
            all_fields.add(topic.get('field', {}).get('display_name'))

    # Cálculos Finais
    avg_percentile = sum(percentile_values) / len(percentile_values) if percentile_values else 0
    
    # H-Index simplificado para o período selecionado
    cites_list = sorted([w.get('cited_by_count', 0) for w in works], reverse=True)
    h_index = sum(1 for i, c in enumerate(cites_list) if c >= i + 1)

    return {
        "Nome": works[0]['authorships'][0]['author']['display_name'] if works else "N/A",
        "Artigos": total_works,
        "% Primeiro Autor": round((first_author_count / total_works) * 100, 2),
        "% Último Autor": round((last_author_count / total_works) * 100, 2),
        "% Corresp. Author": round((corresponding_count / total_works) * 100, 2),
        "Citações Totais": total_citations,
        "H-Index (Período)": h_index,
        "Média Co-autores": round(total_coauthors / total_works, 2),
        "% Open Access": round((oa_count / total_works) * 100, 2),
        "Países (Inst)": ", ".join(list(countries)),
        "Top 10% Percentile": round((top_10_count / total_works) * 100, 2),
        "Top 1% Percentile": round((top_1_count / total_works) * 100, 2),
        "Média Percentil": round(avg_percentile, 2),
        "Fields": ", ".join(list(all_fields)[:5]), # Limitando a 5 para não quebrar a tabela
        "SDGs": ", ".join(list(all_sdgs)),
        "Qtd Authorships": sum(len(w.get('authorships', [])) for w in works)
    }

# --- Interface Streamlit ---

st.title("📊 Analisador de Produtividade Científica (OpenAlex)")
st.markdown("Suba um CSV contendo uma coluna chamada `ORCID` para extrair métricas avançadas.")

# Sidebar de Configurações
with st.sidebar:
    st.header("Configurações")
    email = st.text_input("Seu E-mail (para API)", value="exemplo@dominio.com")
    ano_corte = st.number_input("Considerar artigos a partir de:", min_value=1900, max_value=2026, value=2020)
    uploaded_file = st.file_uploader("Escolha o arquivo CSV", type="csv")

if uploaded_file and email:
    df_input = pd.read_csv(uploaded_file)
    
    if 'ORCID' not in df_input.columns:
        st.error("O CSV deve conter uma coluna chamada 'ORCID'.")
    else:
        orcids = df_input['ORCID'].dropna().unique()
        results = []
        
        progress_bar = st.progress(0)
        status_text = st.empty()

        for i, orcid in enumerate(orcids):
            status_text.text(f"Processando {orcid} ({i+1}/{len(orcids)})...")
            
            # Limpeza do ORCID (caso venha a URL completa)
            orcid_clean = orcid.split('/')[-1]
            
            works = get_openalex_data(orcid_clean, ano_corte, email)
            if works:
                metrics = process_metrics(works, orcid_clean)
                if metrics:
                    metrics['ORCID'] = orcid
                    results.append(metrics)
            
            # Pequena pausa para respeitar a API
            time.sleep(0.1)
            progress_bar.progress((i + 1) / len(orcids))

        if results:
            df_final = pd.DataFrame(results)
            
            st.subheader("🚀 Tabela Comparativa")
            st.dataframe(df_final, use_container_width=True)
            
            # Download
            csv = df_final.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="Baixar Planilha Completa (CSV)",
                data=csv,
                file_name="metrics_openalex.csv",
                mime="text/csv",
            )
        else:
            st.warning("Nenhum dado encontrado para os ORCIDs fornecidos.")

elif not email:
    st.info("Por favor, insira um e-mail para habilitar a busca na API.")
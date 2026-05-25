import streamlit as st
import pandas as pd
import requests
import time
from collections import Counter, defaultdict
from typing import Dict, List, Any, Optional
import plotly.express as px
import plotly.graph_objects as go
from io import BytesIO
import numpy as np

# Configuração da página
st.set_page_config(
    page_title="OpenAlex ORCID Analytics",
    page_icon="📚",
    layout="wide"
)

# Cache para evitar requisições repetidas
@st.cache_data(ttl=3600)
def fetch_author_works(orcid: str, start_year: int) -> List[Dict]:
    """Busca todas as obras de um autor a partir de um ano específico"""
    base_url = "https://api.openalex.org/works"
    all_works = []
    page = 1
    per_page = 25
    max_retries = 3
    
    while True:
        params = {
            "filter": f"author.orcid:{orcid},publication_year:>{start_year-1}",
            "page": page,
            "per-page": per_page,
            "sort": "publication_year:desc"
        }
        
        results = []
        for attempt in range(max_retries):
            try:
                response = requests.get(base_url, params=params, timeout=30)
                response.raise_for_status()
                data = response.json()
                
                results = data.get('results', [])
                if not results:
                    break
                
                all_works.extend(results)
                
                # Verificar próxima página
                if len(results) < per_page:
                    break
                
                page += 1
                time.sleep(0.1)  # Delay respeitoso
                break
                
            except requests.exceptions.RequestException as e:
                if attempt == max_retries - 1:
                    st.warning(f"Falha ao buscar dados para {orcid}: {str(e)}")
                else:
                    time.sleep(2 ** attempt)  # Backoff exponencial
        
        # Condição de parada
        if len(results) < per_page:
            break
    
    return all_works

def calculate_h_index(citations: List[int]) -> int:
    """Calcula o índice H a partir da lista de citações"""
    if not citations:
        return 0
    citations_sorted = sorted(citations, reverse=True)
    h_index = 0
    for i, cit in enumerate(citations_sorted, 1):
        if cit >= i:
            h_index = i
        else:
            break
    return h_index

def safe_get_value(obj, key, default=None):
    """Função segura para obter valores de dicionários que podem ser None"""
    if obj is None or not isinstance(obj, dict):
        return default
    return obj.get(key, default)

def extract_author_metrics(works: List[Dict], orcid: str) -> Optional[Dict[str, Any]]:
    """Extrai todas as métricas solicitadas para um autor"""
    if not works:
        return None
    
    # Informações básicas do autor
    author_name = None
    for work in works:
        authorships = work.get('authorships', [])
        if authorships:
            for authorship in authorships:
                if authorship and isinstance(authorship, dict):
                    author_data = authorship.get('author', {})
                    if author_data and author_data.get('orcid') == orcid:
                        author_name = author_data.get('display_name')
                        if author_name:
                            break
        if author_name:
            break
    
    if not author_name:
        author_name = orcid
    
    total_articles = len(works)
    
    # Inicializar contadores
    first_author_count = 0
    last_author_count = 0
    corresponding_count = 0
    coauthors_per_article = []
    total_citations = 0
    all_citations = []
    fwci_values = []
    percentile_values = []
    top_10_count = 0
    top_1_count = 0
    open_access_count = 0
    
    # Campos e SDGs
    fields_counter = Counter()
    sdg_scores = defaultdict(list)
    countries_counter = Counter()
    
    # Processar cada artigo
    for work in works:
        authorships = work.get('authorships', [])
        
        if not authorships:
            continue
            
        # Encontrar posição do autor
        author_found = False
        for idx, authorship in enumerate(authorships):
            if authorship and isinstance(authorship, dict):
                author_data = authorship.get('author', {})
                if author_data and author_data.get('orcid') == orcid:
                    # Posição do autor
                    if idx == 0:
                        first_author_count += 1
                    if idx == len(authorships) - 1:
                        last_author_count += 1
                    
                    # Corresponding author
                    if authorship.get('is_corresponding', False):
                        corresponding_count += 1
                    
                    # Países das instituições
                    institutions = authorship.get('institutions', [])
                    if institutions:
                        for institution in institutions:
                            if institution and isinstance(institution, dict):
                                country_code = institution.get('country_code')
                                if country_code:
                                    countries_counter[country_code] += 1
                    
                    author_found = True
                    break
        
        # Se o autor não foi encontrado nos authorships, pular este artigo
        if not author_found:
            continue
        
        # Número de coautores neste artigo
        coauthors = [a for a in authorships if a and isinstance(a, dict) and a.get('author', {}).get('orcid') != orcid]
        coauthors_per_article.append(len(coauthors))
        
        # Citações
        cited_by_count = work.get('cited_by_count', 0)
        if cited_by_count is not None:
            total_citations += cited_by_count
            all_citations.append(cited_by_count)
        
        # FWCI
        fwci = work.get('fwci')
        if fwci is not None and isinstance(fwci, (int, float)):
            fwci_values.append(fwci)
        
        # Percentis de citação - CORREÇÃO PRINCIPAL
        percentile_info = work.get('citation_normalized_percentile')
        if percentile_info is not None and isinstance(percentile_info, dict):
            percentile_value = percentile_info.get('value')
            if percentile_value is not None and isinstance(percentile_value, (int, float)):
                percentile_values.append(percentile_value)
            
            # Top 10% e 1%
            if percentile_info.get('is_in_top_10_percent', False):
                top_10_count += 1
            if percentile_info.get('is_in_top_1_percent', False):
                top_1_count += 1
        
        # Open Access
        open_access = work.get('open_access', {})
        if open_access and isinstance(open_access, dict):
            if open_access.get('is_oa', False):
                open_access_count += 1
        
        # Campos de pesquisa (concepts) - nível 0 para áreas principais
        concepts = work.get('concepts', [])
        if concepts:
            for concept in concepts:
                if concept and isinstance(concept, dict):
                    if concept.get('level') == 0:
                        field_name = concept.get('display_name', 'Unknown')
                        if field_name:
                            fields_counter[field_name] += 1
        
        # Sustainable Development Goals
        sdgs = work.get('sustainable_development_goals', [])
        if sdgs:
            for sdg in sdgs:
                if sdg and isinstance(sdg, dict):
                    sdg_id = sdg.get('id')
                    sdg_score = sdg.get('score', 0)
                    if sdg_id and sdg_score is not None:
                        sdg_scores[sdg_id].append(sdg_score)
    
    # Se não houver dados válidos
    if total_articles == 0:
        return None
    
    # Calcular métricas finais
    h_index = calculate_h_index(all_citations)
    
    # Percentuais
    percent_first_author = (first_author_count / total_articles * 100) if total_articles > 0 else 0
    percent_last_author = (last_author_count / total_articles * 100) if total_articles > 0 else 0
    percent_corresponding = (corresponding_count / total_articles * 100) if total_articles > 0 else 0
    percent_open_access = (open_access_count / total_articles * 100) if total_articles > 0 else 0
    percent_top_10 = (top_10_count / total_articles * 100) if total_articles > 0 else 0
    percent_top_1 = (top_1_count / total_articles * 100) if total_articles > 0 else 0
    
    # Médias
    avg_fwci = np.mean(fwci_values) if fwci_values else 0
    avg_coauthors = np.mean(coauthors_per_article) if coauthors_per_article else 0
    avg_percentile = np.mean(percentile_values) if percentile_values else 0
    
    # SDGs com scores médios
    sdg_avg_scores = {sdg_id: np.mean(scores) for sdg_id, scores in sdg_scores.items()}
    
    # Principais campos e SDGs
    top_fields = [field for field, _ in fields_counter.most_common(5)]
    top_sdgs = sorted(sdg_avg_scores.items(), key=lambda x: x[1], reverse=True)[:5]
    
    # Países mais frequentes
    top_countries = [country for country, _ in countries_counter.most_common(5)]
    
    return {
        'ORCID': orcid,
        'Nome': author_name,
        'Total_Artigos': total_articles,
        'Total_Citacoes': total_citations,
        'H_Index': h_index,
        'Percent_Primeiro_Autor': round(percent_first_author, 2),
        'Percent_Ultimo_Autor': round(percent_last_author, 2),
        'Percent_Corresponding': round(percent_corresponding, 2),
        'FWCI_Medio': round(avg_fwci, 3),
        'Media_Coautores': round(avg_coauthors, 2),
        'Percent_Open_Access': round(percent_open_access, 2),
        'Percent_Top_10': round(percent_top_10, 2),
        'Percent_Top_1': round(percent_top_1, 2),
        'Percentile_Medio': round(avg_percentile, 2),
        'Principais_Campos': ', '.join(top_fields[:3]) if top_fields else 'N/A',
        'Principais_SDGs': ', '.join([f"{sdg_id}" for sdg_id, _ in top_sdgs[:3]]) if top_sdgs else 'N/A',
        'SDGs_Detalhado': str(dict(list(sdg_avg_scores.items())[:5])) if sdg_avg_scores else '{}',
        'Paises_Principais': ', '.join(top_countries[:3]) if top_countries else 'N/A',
        'SDG_Scores_Medios': round(np.mean(list(sdg_avg_scores.values())) if sdg_avg_scores else 0, 3)
    }

def main():
    st.title("📊 OpenAlex - Análise Comparativa de Pesquisadores")
    st.markdown("""
    ### 📋 Instruções:
    1. Faça upload de um arquivo CSV contendo uma coluna chamada **'ORCID'**
    2. Defina o ano inicial para coleta dos artigos
    3. Clique em **'Analisar'** e aguarde o processamento
    4. Visualize os resultados e faça o download
    """)
    
    # Sidebar com configurações
    with st.sidebar:
        st.header("⚙️ Configurações")
        
        uploaded_file = st.file_uploader(
            "📁 Arquivo CSV com ORCIDs",
            type=['csv'],
            help="O arquivo deve ter uma coluna chamada 'ORCID'"
        )
        
        start_year = st.number_input(
            "📅 Ano inicial para coleta:",
            min_value=1900,
            max_value=2024,
            value=2020,
            step=1,
            help="Artigos publicados a partir deste ano serão considerados"
        )
        
        delay_time = st.slider(
            "⏱️ Delay entre requisições (segundos):",
            min_value=0.1,
            max_value=2.0,
            value=0.5,
            step=0.1,
            help="Aumente o delay se houver erros de rate limit"
        )
        
        analyze_button = st.button("🔍 INICIAR ANÁLISE", type="primary", use_container_width=True)
    
    if analyze_button and uploaded_file:
        try:
            # Ler ORCIDs
            df_orcids = pd.read_csv(uploaded_file)
            
            if 'ORCID' not in df_orcids.columns:
                st.error("❌ O arquivo CSV deve conter uma coluna chamada 'ORCID'")
                return
            
            orcids = df_orcids['ORCID'].dropna().tolist()
            # Limpar ORCIDs (remover espaços e garantir formato)
            orcids = [str(orcid).strip() for orcid in orcids if str(orcid).strip()]
            
            st.info(f"📊 Encontrados **{len(orcids)}** ORCIDs para análise")
            
            # Barra de progresso
            progress_bar = st.progress(0)
            status_text = st.empty()
            metrics_container = st.empty()
            
            all_authors_data = []
            failed_orcids = []
            
            # Processar cada ORCID
            for idx, orcid in enumerate(orcids):
                status_text.text(f"🔄 Processando {orcid}... ({idx+1}/{len(orcids)})")
                
                try:
                    # Buscar obras
                    works = fetch_author_works(orcid, start_year)
                    
                    if works:
                        author_metrics = extract_author_metrics(works, orcid)
                        if author_metrics and author_metrics['Total_Artigos'] > 0:
                            all_authors_data.append(author_metrics)
                            
                            # Mostrar progresso
                            with metrics_container.container():
                                col1, col2, col3 = st.columns(3)
                                col1.metric("✅ Processados", f"{idx+1}/{len(orcids)}")
                                col2.metric("📝 Artigos encontrados", author_metrics['Total_Artigos'])
                                col3.metric("📊 H-Index", author_metrics['H_Index'])
                        else:
                            failed_orcids.append(orcid)
                            st.warning(f"⚠️ Nenhum artigo válido encontrado para {orcid} a partir de {start_year}")
                    else:
                        failed_orcids.append(orcid)
                        st.warning(f"⚠️ Nenhum artigo encontrado para {orcid} a partir de {start_year}")
                        
                except Exception as e:
                    failed_orcids.append(orcid)
                    st.error(f"❌ Erro ao processar {orcid}: {str(e)}")
                
                progress_bar.progress((idx + 1) / len(orcids))
                time.sleep(delay_time)
            
            status_text.text("✅ Análise concluída!")
            
            # Mostrar ORCIDs que falharam
            if failed_orcids:
                with st.expander(f"⚠️ {len(failed_orcids)} ORCID(s) não processado(s)"):
                    st.write("\n".join(failed_orcids))
            
            # Exibir resultados
            if all_authors_data:
                df_results = pd.DataFrame(all_authors_data)
                
                # Abas para organização
                tab1, tab2, tab3, tab4 = st.tabs(["📊 Comparativo", "📈 Gráficos", "🔬 Detalhes Técnicos", "💾 Exportar"])
                
                with tab1:
                    st.subheader("📋 Tabela Comparativa de Pesquisadores")
                    
                    # Colunas principais para exibição
                    main_cols = ['Nome', 'Total_Artigos', 'Total_Citacoes', 'H_Index', 
                                'Percent_Primeiro_Autor', 'Percent_Ultimo_Autor', 
                                'FWCI_Medio', 'Percent_Open_Access', 'Percent_Top_10']
                    
                    # Verificar se as colunas existem
                    available_cols = [col for col in main_cols if col in df_results.columns]
                    
                    st.dataframe(
                        df_results[available_cols].style.background_gradient(cmap='Blues', subset=['Total_Artigos', 'H_Index']),
                        use_container_width=True,
                        height=400
                    )
                    
                    # Tabela completa
                    with st.expander("📑 Ver todas as colunas"):
                        st.dataframe(df_results, use_container_width=True)
                
                with tab2:
                    st.subheader("📊 Visualizações Gráficas")
                    
                    if len(df_results) > 0:
                        col1, col2 = st.columns(2)
                        
                        with col1:
                            # Gráfico de barras - Artigos
                            fig1 = px.bar(df_results, x='Nome', y='Total_Artigos', 
                                         title='Total de Artigos por Pesquisador',
                                         color='Total_Artigos', color_continuous_scale='Viridis',
                                         text='Total_Artigos')
                            fig1.update_traces(textposition='outside')
                            st.plotly_chart(fig1, use_container_width=True)
                            
                            # Gráfico - H-Index
                            fig2 = px.bar(df_results, x='Nome', y='H_Index',
                                         title='Índice H', color='H_Index',
                                         color_continuous_scale='Reds',
                                         text='H_Index')
                            fig2.update_traces(textposition='outside')
                            st.plotly_chart(fig2, use_container_width=True)
                        
                        with col2:
                            # Scatter plot
                            fig3 = px.scatter(df_results, x='Total_Artigos', y='Total_Citacoes',
                                             text='Nome', title='Artigos vs Citações',
                                             size='H_Index', color='FWCI_Medio',
                                             color_continuous_scale='Plasma',
                                             hover_data=['Percent_Top_10'])
                            fig3.update_traces(textposition='top center')
                            st.plotly_chart(fig3, use_container_width=True)
                            
                            # Radar chart
                            radar_metrics = ['Percent_Primeiro_Autor', 'Percent_Ultimo_Autor',
                                           'Percent_Open_Access', 'Percent_Top_10', 'Percent_Top_1']
                            
                            # Verificar quais métricas existem
                            available_radar = [m for m in radar_metrics if m in df_results.columns]
                            
                            if available_radar:
                                fig4 = go.Figure()
                                for _, row in df_results.iterrows():
                                    fig4.add_trace(go.Scatterpolar(
                                        r=[row[m] for m in available_radar],
                                        theta=available_radar,
                                        fill='toself',
                                        name=row['Nome'][:20]
                                    ))
                                fig4.update_layout(
                                    polar=dict(radicalaxis=dict(visible=True, range=[0, 100])),
                                    title="Comparação de Métricas Percentuais",
                                    showlegend=True
                                )
                                st.plotly_chart(fig4, use_container_width=True)
                        
                        # Heatmap de correlações
                        numeric_cols = ['Total_Artigos', 'Total_Citacoes', 'H_Index', 
                                       'Percent_Primeiro_Autor', 'FWCI_Medio', 'Media_Coautores',
                                       'Percent_Open_Access', 'Percent_Top_10']
                        
                        available_numeric = [col for col in numeric_cols if col in df_results.columns]
                        
                        if len(available_numeric) > 1:
                            corr_matrix = df_results[available_numeric].corr()
                            fig5 = px.imshow(corr_matrix, text_auto=True, aspect="auto",
                                            color_continuous_scale='RdBu_r', title="Correlações entre Métricas")
                            st.plotly_chart(fig5, use_container_width=True)
                
                with tab3:
                    st.subheader("🔬 Detalhes Técnicos por Pesquisador")
                    
                    for _, row in df_results.iterrows():
                        with st.expander(f"📌 {row['Nome']} (ORCID: {row['ORCID']})"):
                            col1, col2, col3 = st.columns(3)
                            
                            with col1:
                                st.metric("Total de Artigos", row['Total_Artigos'])
                                st.metric("Total de Citações", f"{row['Total_Citacoes']:,}")
                                st.metric("Índice H", row['H_Index'])
                                st.metric("FWCI Médio", f"{row['FWCI_Medio']:.3f}")
                            
                            with col2:
                                st.metric("Média de Coautores", f"{row['Media_Coautores']:.1f}")
                                st.metric("% Primeiro Autor", f"{row['Percent_Primeiro_Autor']}%")
                                st.metric("% Último Autor", f"{row['Percent_Ultimo_Autor']}%")
                                st.metric("% Corresponding", f"{row['Percent_Corresponding']}%")
                            
                            with col3:
                                st.metric("% Open Access", f"{row['Percent_Open_Access']}%")
                                st.metric("% Top 10%", f"{row['Percent_Top_10']}%")
                                st.metric("% Top 1%", f"{row['Percent_Top_1']}%")
                                st.metric("Percentil Médio", f"{row['Percentile_Medio']:.1f}")
                            
                            st.write("**Principais Campos de Pesquisa:**", row.get('Principais_Campos', 'N/A'))
                            st.write("**Principais Países:**", row.get('Paises_Principais', 'N/A'))
                            st.write("**SDGs com Scores:**", row.get('SDGs_Detalhado', 'N/A'))
                
                with tab4:
                    st.subheader("💾 Exportar Resultados")
                    
                    col1, col2, col3 = st.columns(3)
                    
                    with col1:
                        # CSV
                        csv = df_results.to_csv(index=False)
                        st.download_button(
                            label="📥 Download CSV",
                            data=csv,
                            file_name=f"openalex_analysis_{start_year}.csv",
                            mime="text/csv",
                            use_container_width=True
                        )
                    
                    with col2:
                        # Excel
                        output = BytesIO()
                        with pd.ExcelWriter(output, engine='openpyxl') as writer:
                            df_results.to_excel(writer, sheet_name='Análise ORCID', index=False)
                        
                        st.download_button(
                            label="📊 Download Excel",
                            data=output.getvalue(),
                            file_name=f"openalex_analysis_{start_year}.xlsx",
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            use_container_width=True
                        )
                    
                    with col3:
                        # JSON
                        json_str = df_results.to_json(orient='records', indent=2, force_ascii=False)
                        st.download_button(
                            label="🔧 Download JSON",
                            data=json_str,
                            file_name=f"openalex_analysis_{start_year}.json",
                            mime="application/json",
                            use_container_width=True
                        )
                    
                    # Estatísticas resumidas
                    st.subheader("📈 Estatísticas Agregadas")
                    stat_col1, stat_col2, stat_col3, stat_col4 = st.columns(4)
                    
                    with stat_col1:
                        st.metric("Total Pesquisadores", len(df_results))
                    with stat_col2:
                        st.metric("Total Artigos", f"{df_results['Total_Artigos'].sum():,}")
                    with stat_col3:
                        st.metric("Total Citações", f"{df_results['Total_Citacoes'].sum():,}")
                    with stat_col4:
                        st.metric("Média H-Index", f"{df_results['H_Index'].mean():.1f}")
                
            else:
                st.error("❌ Nenhum dado encontrado para os ORCIDs fornecidos no período especificado.")
                
        except Exception as e:
            st.error(f"❌ Erro durante o processamento: {str(e)}")
            st.exception(e)
    
    elif analyze_button and not uploaded_file:
        st.warning("⚠️ Por favor, faça o upload de um arquivo CSV primeiro.")

if __name__ == "__main__":
    main()
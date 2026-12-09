import streamlit as st
import pandas as pd
import numpy as np
import folium
from folium.plugins import Fullscreen
from streamlit_folium import st_folium
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp
import requests
import sqlite3 # NOUVEAU : Base de données SQLite
import json
import os

# =========================================================
# CONFIGURATION DE LA PAGE
# =========================================================
st.set_page_config(
    page_title="Optimisation Collecte Déchets - Casablanca",
    page_icon="🚛",
    layout="wide"
)

st.title("🚛 Optimisation de la collecte des déchets")
st.markdown("Cette application calcule l'itinéraire optimal d'un camion en fonction du **tonnage** et de la **priorité**.")

# Nom de la base de données
DB_NAME = "donnees_camion.db"

# =========================================================
# GESTION DE LA BASE DE DONNÉES (SQLITE)
# =========================================================
def init_db():
    """Crée les tables si elles n'existent pas."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    # Table pour les bacs
    c.execute('''
        CREATE TABLE IF NOT EXISTS bacs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nom TEXT,
            tonnage REAL,
            priorite INTEGER,
            lat REAL,
            lon REAL
        )
    ''')
    # Table pour les résultats
    c.execute('''
        CREATE TABLE IF NOT EXISTS resultats (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            donnees_json TEXT
        )
    ''')
    conn.commit()
    conn.close()

def sauvegarder_bacs(df):
    """Sauvegarde le tableau des bacs dans SQLite."""
    conn = sqlite3.connect(DB_NAME)
    df.to_sql('bacs', conn, if_exists='replace', index=False)
    conn.close()

def charger_bacs():
    """Charge le tableau des bacs depuis SQLite."""
    conn = sqlite3.connect(DB_NAME)
    try:
        df = pd.read_sql('SELECT nom, tonnage, priorite, lat, lon FROM bacs', conn)
    except:
        df = pd.DataFrame()
    conn.close()
    return df

def sauvegarder_resultats(resultats_dict):
    """Sauvegarde les résultats du calcul dans SQLite au format JSON."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    json_str = json.dumps(resultats_dict)
    c.execute('''
        INSERT INTO resultats (id, donnees_json) VALUES (1, ?)
        ON CONFLICT(id) DO UPDATE SET donnees_json=excluded.donnees_json
    ''', (json_str,))
    conn.commit()
    conn.close()

def charger_resultats():
    """Charge les résultats depuis SQLite."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute('SELECT donnees_json FROM resultats WHERE id = 1')
    row = c.fetchone()
    conn.close()
    if row:
        return json.loads(row[0])
    return None

def vider_db():
    """Vide complètement la base de données."""
    conn = sqlite3.connect(DB_NAME)
    c = conn.cursor()
    c.execute('DROP TABLE IF EXISTS bacs')
    c.execute('DROP TABLE IF EXISTS resultats')
    conn.commit()
    conn.close()
    init_db()

# Initialisation de la base au démarrage
init_db()

# =========================================================
# INITIALISATION DE LA MÉMOIRE (Chargement depuis SQLite)
# =========================================================
if "resultats" not in st.session_state:
    st.session_state.resultats = charger_resultats()

if "fichier_actuel" not in st.session_state:
    st.session_state.fichier_actuel = None

# =========================================================
# BARRE LATÉRALE : PARAMÈTRES
# =========================================================
with st.sidebar:
    st.header("⚙️ Paramètres du camion")
    capacite_camion = st.number_input(
        "Capacité maximale (tonnes)",
        min_value=1.0, max_value=200.0, value=14.0, step=0.5
    )
    
    vitesse_moyenne = 25

    st.header("📍 Coordonnées du dépôt")
    depot_lat = st.number_input("Latitude dépôt", value=33.454679632627425, format="%.15f")
    depot_lon = st.number_input("Longitude dépôt", value=-7.5165075382799795, format="%.15f")

    st.header("📂 Données des bacs")
    uploaded_file = st.file_uploader("Importer un fichier CSV ou Excel", type=["csv", "xlsx", "xls"])
    
    st.markdown("---")
    if st.button("🗑️ Réinitialiser la page", use_container_width=True, type="secondary"):
        vider_db()
        st.session_state.resultats = None
        st.session_state.df_edite = None
        st.session_state.fichier_actuel = None
        st.rerun()

# =========================================================
# CHARGEMENT DES DONNÉES
# =========================================================
@st.cache_data
def donnees_exemple():
    return pd.DataFrame({
        "nom": ["Maarif", "Ain Diab", "Sidi Moumen", "Hay Hassani", "Sidi Belyout",
                "Anfa", "Roches Noires", "Mers Sultan", "Derb Sultan", "Oulfa",
                "Sidi Maarouf", "Californie"],
        "tonnage": [2.5, 1.8, 3.2, 2.1, 1.5, 2.8, 1.2, 2.0, 1.7, 2.4, 3.0, 1.9],
        "priorite": [1, 2, 1, 2, 1, 2, 2, 1, 2, 1, 2, 2],
        "lat": [33.5869, 33.5917, 33.6072, 33.5678, 33.5950, 33.6028,
                33.6055, 33.5886, 33.5805, 33.5462, 33.5350, 33.5450],
        "lon": [-7.6320, -7.6780, -7.5380, -7.6650, -7.6180, -7.6520,
                -7.5980, -7.6230, -7.6350, -7.6520, -7.6410, -7.6210]
    })

# --- 1. Si un fichier vient d'être importé ---
if uploaded_file is not None:
    if st.session_state.fichier_actuel != uploaded_file.name:
        try:
            if uploaded_file.name.endswith('.csv'):
                df_import = pd.read_csv(uploaded_file, sep=';', dtype=str)
                df_import = df_import.dropna(how='all')
                df_import = df_import[df_import['nom'].notna() & (df_import['nom'].str.strip() != '')]
            else:
                df_import = pd.read_excel(uploaded_file, dtype=str)
                
            colonnes_voulues = ["nom", "tonnage", "priorite", "lat", "lon"]
            if not set(colonnes_voulues).issubset(df_import.columns):
                st.error(f"Le fichier doit contenir exactement les colonnes : {colonnes_voulues}")
                st.stop()
            
            df_import["tonnage"] = df_import["tonnage"].str.replace(',', '.').astype(float)
            df_import["priorite"] = pd.to_numeric(df_import["priorite"], errors="coerce").fillna(2).astype(int)
            df_import["lat"] = df_import["lat"].str.replace(',', '.').astype(float)
            df_import["lon"] = df_import["lon"].str.replace(',', '.').astype(float)
            
            st.session_state.df_edite = df_import[colonnes_voulues].copy()
            st.session_state.fichier_actuel = uploaded_file.name
            
            # Sauvegarde SQLite
            sauvegarder_bacs(st.session_state.df_edite)
            
            st.success(f"✅ {len(st.session_state.df_edite)} bacs importés avec succès !")
            st.rerun()
        except Exception as e:
            st.error(f"Erreur de lecture du fichier. Vérifiez les colonnes : {e}")
            st.stop()

# --- 2. Si pas de fichier mais une sauvegarde existe dans SQLite ---
elif "df_edite" not in st.session_state or st.session_state.df_edite is None:
    df_sql = charger_bacs()
    if not df_sql.empty:
        st.session_state.df_edite = df_sql
    else:
        # --- 3. Si vraiment rien, on met les données d'exemple ---
        st.session_state.df_edite = donnees_exemple()
        st.session_state.fichier_actuel = None
        if uploaded_file is None:
            st.info("ℹ️ Données d'exemple utilisées. Vous pouvez les modifier ci-dessous ou importer un fichier.")
        sauvegarder_bacs(st.session_state.df_edite)

st.session_state.df_edite["priorite"] = pd.to_numeric(st.session_state.df_edite["priorite"], errors="coerce").fillna(2).astype(int)

# =========================================================
# AFFICHAGE ET MODIFICATION DES DONNÉES
# =========================================================
st.subheader("📋 Données des bacs (Modifiables)")
st.markdown("Vous pouvez modifier les valeurs, ajouter des lignes ou en supprimer. **1 = Top priorité**, **2 = Secondaire**.")

col_btn1, col_btn2 = st.columns([1, 4])
with col_btn1:
    if st.button("➕ Ajouter 1 ligne"):
        nouvelle_ligne = pd.DataFrame({"nom": [""], "tonnage": [0.0], "priorite": [2], "lat": [depot_lat], "lon": [depot_lon]})
        st.session_state.df_edite = pd.concat([st.session_state.df_edite, nouvelle_ligne], ignore_index=True)
        sauvegarder_bacs(st.session_state.df_edite)
        st.rerun()

with col_btn2:
    if st.checkbox("Générer 100 lignes vides (pour préparer la saisie)"):
        if len(st.session_state.df_edite) < 100:
            lignes_manquantes = 100 - len(st.session_state.df_edite)
            nouvelles_lignes = pd.DataFrame({
                "nom": [""] * lignes_manquantes,
                "tonnage": [0.0] * lignes_manquantes,
                "priorite": [2] * lignes_manquantes,
                "lat": [depot_lat] * lignes_manquantes,
                "lon": [depot_lon] * lignes_manquantes
            })
            st.session_state.df_edite = pd.concat([st.session_state.df_edite, nouvelles_lignes], ignore_index=True)
            sauvegarder_bacs(st.session_state.df_edite)
            st.rerun()

# Détection des modifications du tableau pour sauvegarde automatique
data_bacs = st.data_editor(
    st.session_state.df_edite,
    num_rows="dynamic",
    use_container_width=True,
    column_config={
        "nom": st.column_config.TextColumn("Nom du lieu", required=True),
        "tonnage": st.column_config.NumberColumn("Tonnage (T)", min_value=0.0, step=0.1, format="%.2f", required=True),
        "priorite": st.column_config.NumberColumn("Priorité (1 ou 2)", min_value=1, max_value=2, step=1, required=True),
        "lat": st.column_config.NumberColumn("Latitude", format="%.6f", required=True),
        "lon": st.column_config.NumberColumn("Longitude", format="%.6f", required=True),
    }
)

# Si le tableau a été modifié manuellement par l'utilisateur
if not data_bacs.equals(st.session_state.df_edite):
    st.session_state.df_edite = data_bacs
    sauvegarder_bacs(st.session_state.df_edite) # Sauvegarde SQLite

data_bacs["tonnage"] = pd.to_numeric(data_bacs["tonnage"], errors="coerce")
data_bacs["lat"] = pd.to_numeric(data_bacs["lat"], errors="coerce")
data_bacs["lon"] = pd.to_numeric(data_bacs["lon"], errors="coerce")

data_bacs_propres = data_bacs.dropna(subset=["nom", "tonnage", "lat", "lon"]).copy()
data_bacs_propres = data_bacs_propres[data_bacs_propres["nom"].astype(str).str.strip() != ""]
data_bacs_propres["tonnage"] = data_bacs_propres["tonnage"].fillna(0.0)

if len(data_bacs_propres) > 0:
    total_tonnage = data_bacs_propres["tonnage"].sum()
    st.metric("Tonnage total à collecter (lignes valides)", f"{total_tonnage:.2f} T")
    nb_voyages_min = int(np.ceil(total_tonnage / capacite_camion))
    st.metric("Nombre minimal de voyages requis", nb_voyages_min)

# =========================================================
# FONCTIONS
# =========================================================
def calculer_matrice_distances(lats, lons):
    R = 6371000
    n = len(lats)
    matrice = np.zeros((n, n))
    for i in range(n):
        for j in range(n):
            if i == j: continue
            lat1, lon1 = np.radians(lats[i]), np.radians(lons[i])
            lat2, lon2 = np.radians(lats[j]), np.radians(lons[j])
            dlat, dlon = lat2 - lat1, lon2 - lon1
            a = np.sin(dlat/2)**2 + np.cos(lat1)*np.cos(lat2)*np.sin(dlon/2)**2
            matrice[i][j] = R * (2 * np.arctan2(np.sqrt(a), np.sqrt(1-a)))
    return matrice.astype(int)

def penalites_par_noeud(priorites):
    penalites = np.zeros(len(priorites), dtype=int)
    for i, p in enumerate(priorites):
        if p == 1:
            penalites[i] = 0 
        else:
            penalites[i] = 10000 
    return penalites

def resoudre_cvrp_multi(distance_matrix, demandes_kg, capacite_kg, penalites_dest, nb_voyages):
    n = len(distance_matrix)
    manager = pywrapcp.RoutingIndexManager(n, nb_voyages, 0)
    routing = pywrapcp.RoutingModel(manager)

    def distance_callback(from_index, to_index):
        from_node = manager.IndexToNode(from_index)
        to_node = manager.IndexToNode(to_index)
        return int(distance_matrix[from_node][to_node]) + int(penalites_dest[to_node])

    transit_idx = routing.RegisterTransitCallback(distance_callback)
    routing.SetArcCostEvaluatorOfAllVehicles(transit_idx)

    def demande_callback(from_index):
        return demandes_kg[manager.IndexToNode(from_index)]
    demande_idx = routing.RegisterUnaryTransitCallback(demande_callback)
    capacites = [capacite_kg] * nb_voyages
    routing.AddDimensionWithVehicleCapacity(demande_idx, 0, capacites, True, "Tonnage")

    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds = 15

    return routing.SolveWithParameters(params), manager, routing

# =========================================================
# CALCUL DE L'ITINÉRAIRE
# =========================================================
if st.button("🚀 Calculer l'itinéraire optimal", type="primary", use_container_width=True):

    if len(data_bacs_propres) == 0:
        st.error("Veuillez remplir au moins une ligne avec un nom de lieu et des coordonnées valides.")
        st.stop()

    df_complet = pd.concat([
        pd.DataFrame({"nom": ["🏭 Dépôt"], "tonnage": [0.0], "priorite": [1], "lat": [depot_lat], "lon": [depot_lon]}),
        data_bacs_propres.reset_index(drop=True)
    ], ignore_index=True)

    try:
        df_complet["lat"] = pd.to_numeric(df_complet["lat"], errors="coerce")
        df_complet["lon"] = pd.to_numeric(df_complet["lon"], errors="coerce")
        
        if df_complet["lat"].isna().any() or df_complet["lon"].isna().any():
            st.error("❌ Il y a des cases vides (None) dans vos coordonnées. Veuillez les corriger.")
            st.stop()

        if (df_complet["lat"].abs() > 90).any() or (df_complet["lon"].abs() > 180).any():
            st.error("❌ Les coordonnées sont fausses ! La Latitude doit être entre -90 et 90, et la Longitude entre -180 et 180.")
            st.stop()
    except Exception as e:
        st.error(f"Erreur de format dans les coordonnées : {e}")
        st.stop()

    lats = df_complet["lat"].tolist()
    lons = df_complet["lon"].tolist()
    priorites = df_complet["priorite"].tolist()
    demandes_kg = [int(t * 1000) for t in df_complet["tonnage"].tolist()]
    capacite_kg = int(capacite_camion * 1000)

    tonnage_total_a_collecter = sum(demandes_kg)
    nb_voyages = max(1, int(np.ceil(tonnage_total_a_collecter / capacite_kg))) if capacite_kg > 0 else 1

    penalites = penalites_par_noeud(priorites)

    with st.spinner(f"Calcul de la meilleure tournée en cours ({nb_voyages} voyages)..."):
        dist_matrix = calculer_matrice_distances(lats, lons)
        solution, manager, routing = resoudre_cvrp_multi(
            dist_matrix, demandes_kg, capacite_kg, penalites, nb_voyages
        )

    if solution is None:
        st.error("❌ Erreur : impossible de trouver une solution avec ces paramètres.")
        st.session_state.resultats = None
        sauvegarder_resultats(None)
    else:
        tournees = []
        distance_totale = 0
        tonnage_total = 0

        for v in range(nb_voyages):
            index = routing.Start(v)
            route = []
            charge_t = 0

            while not routing.IsEnd(index):
                node = manager.IndexToNode(index)
                tonnage = df_complet.iloc[node]["tonnage"]
                prio = int(df_complet.iloc[node]["priorite"])
                charge_t += tonnage
                if node != 0:
                    tonnage_total += tonnage

                route.append({
                    "Voyage": v + 1,
                    "Lieu": df_complet.iloc[node]["nom"],
                    "Priorité": prio,
                    "Tonnage (T)": round(tonnage, 2),
                    "Charge T cumulée": round(charge_t, 2),
                    "Lat": df_complet.iloc[node]["lat"],
                    "Lon": df_complet.iloc[node]["lon"]
                })

                next_index = solution.Value(routing.NextVar(index))
                distance_totale += routing.GetArcCostForVehicle(index, next_index, v)
                index = next_index

            route.append({
                "Voyage": v + 1,
                "Lieu": df_complet.iloc[0]["nom"],
                "Priorité": 1,
                "Tonnage (T)": 0.0,
                "Charge T cumulée": round(charge_t, 2),
                "Lat": df_complet.iloc[0]["lat"],
                "Lon": df_complet.iloc[0]["lon"]
            })

            if len(route) > 2:
                tournees.extend(route)

        st.session_state.resultats = {
            "tournees": tournees,
            "distance_totale": distance_totale,
            "tonnage_total": tonnage_total,
            "capacite_camion": capacite_camion,
            "vitesse_moyenne": vitesse_moyenne,
            "lats": lats,
            "lons": lons,
            "nb_voyages": nb_voyages
        }
        
        # --- SAUVEGARDE DES RÉSULTATS DANS SQLITE ---
        sauvegarder_resultats(st.session_state.resultats)

# =========================================================
# AFFICHAGE DES RÉSULTATS ET DE LA CARTE
# =========================================================
if st.session_state.resultats is not None:
    res = st.session_state.resultats

    st.header(f"📊 Résultats de l'optimisation ({res['nb_voyages']} voyage(s))")

    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Distance totale", f"{res['distance_totale']/1000:.2f} km")
    col2.metric("Tonnage collecté", f"{res['tonnage_total']:.2f} T")
    col3.metric("Capacité camion", f"{res['capacite_camion']:.2f} T")
    duree_h = (res['distance_totale'] / 1000) / res['vitesse_moyenne']
    col4.metric("Durée estimée (à 25 km/h)", f"{duree_h:.2f} h")

    st.subheader("🗺️ Ordre de collecte par voyage")
    df_route = pd.DataFrame(res['tournees'])
    st.dataframe(df_route, use_container_width=True)

    st.subheader("🎯 Vérification de la priorisation")
    for v in sorted(df_route["Voyage"].unique()):
        sous = df_route[(df_route["Voyage"] == v) & (df_route["Lieu"] != "🏭 Dépôt")]
        if sous.empty:
            continue
        ordre_prios = sous["Priorité"].tolist()
        ok = all(ordre_prios[i] <= ordre_prios[i+1] for i in range(len(ordre_prios)-1))
        st.write(f"**Voyage {v}** : Ordre des priorités {ordre_prios} — {'✅ respectée' if ok else '⚠️ ordre mixte'}")

    st.subheader("📍 Carte de l'itinéraire")
    
    mode_trajet = st.radio(
        "Type de trajet à afficher :",
        ["Vol d'oiseau (lignes droites)", "Routier (suit les rues)"],
        horizontal=True
    )

    m = folium.Map(location=[np.mean(res['lats']), np.mean(res['lons'])], zoom_start=12)
    
    Fullscreen(
        position="topright",
        title="Agrandir la carte",
        title_cancel="Quitter le plein écran",
        force_separate_button=True,
    ).add_to(m)

    couleurs = ["blue", "purple", "orange", "darkred", "cadetblue", "darkgreen"]

    for v in range(1, res['nb_voyages'] + 1):
        df_voyage = df_route[df_route["Voyage"] == v]
        if df_voyage.empty: continue

        for i, row in df_voyage.iterrows():
            if "Dépôt" in row["Lieu"]:
                icone, couleur_m = "home", "red"
            elif row["Priorité"] == 1:
                icone, couleur_m = "star", "darkblue"
            else:
                icone, couleur_m = "trash", "green"

            folium.Marker(
                location=[row["Lat"], row["Lon"]],
                popup=(f"Voyage {v} - {row['Lieu']}<br>"
                       f"Priorité : {row['Priorité']}<br>"
                       f"Tonnage : {row['Tonnage (T)']} T"),
                icon=folium.Icon(color=couleur_m, icon=icone, prefix="fa")
            ).add_to(m)

        if mode_trajet == "Vol d'oiseau (lignes droites)":
            coords = [[row["Lat"], row["Lon"]] for i, row in df_voyage.iterrows()]
            folium.PolyLine(coords, color=couleurs[(v-1) % len(couleurs)],
                            weight=4, opacity=0.8, tooltip=f"Voyage {v}").add_to(m)
        
        else:
            points = [(row["Lon"], row["Lat"]) for i, row in df_voyage.iterrows()]
            
            for i in range(len(points) - 1):
                start = points[i]
                end = points[i+1]
                
                url = f"http://router.project-osrm.org/route/v1/driving/{start[0]},{start[1]};{end[0]},{end[1]}?geometries=geojson"
                
                try:
                    response = requests.get(url, timeout=5)
                    if response.status_code == 200:
                        data = response.json()
                        if data['routes']:
                            route_coords = [(coord[1], coord[0]) for coord in data['routes'][0]['geometry']['coordinates']]
                            
                            folium.PolyLine(route_coords, color=couleurs[(v-1) % len(couleurs)],
                                            weight=4, opacity=0.8, tooltip=f"Voyage {v}").add_to(m)
                except Exception as e:
                    folium.PolyLine([[start[1], start[0]], [end[1], end[0]]], 
                                    color="grey", weight=2, dash_array='5').add_to(m)

    st_folium(m, width=None, height=600, use_container_width=True)

    csv_export = df_route.to_csv(index=False).encode("utf-8")
    st.download_button("⬇️ Télécharger l'itinéraire complet (CSV)",
                       csv_export, "itineraires_multi_voyages.csv", "text/csv",
                       use_container_width=True)

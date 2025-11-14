#!/usr/bin/env python3
import time
import os
import re
from collections import defaultdict

from ytmusicapi import YTMusic
from ytmusicapi.exceptions import YTMusicServerError
from spotipy.oauth2 import SpotifyOAuth
import spotipy

from config import (
    SPOTIFY_CLIENT_ID,
    SPOTIFY_CLIENT_SECRET,
    SPOTIFY_REDIRECT_URI,
    YTMUSIC_AUTH_FILE,
    YOUTUBE_PLAYLIST_ID,
    SPOTIFY_PLAYLIST_ID,
)

# ----------------------------------------------------
# COLORS
# ----------------------------------------------------
RESET = "\033[0m"
BOLD = "\033[1m"

CYAN = "\033[96m"
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
MAGENTA = "\033[95m"


# ----------------------------------------------------
# HELPERS
# ----------------------------------------------------
def clear_screen():
    os.system("clear" if os.name != "nt" else "cls")


def header(title):
    print(f"{CYAN}{BOLD}──────────────────────────────────────────────{RESET}")
    print(f"{CYAN}{BOLD} {title}{RESET}")
    print(f"{CYAN}{BOLD}──────────────────────────────────────────────{RESET}")


def normalize_title(text):
    """Normalize titles heavily to reduce false mismatches."""
    text = (text or "").lower()
    text = re.sub(r"\(.*?\)", "", text)
    text = re.sub(r"\[.*?\]", "", text)
    text = re.sub(r"[^\w\s]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def yt_key(track):
    title = track.get("title", "") or ""
    artists = track.get("artists", [])
    artist = artists[0]["name"] if artists else ""
    return normalize_title(f"{title} - {artist}")


def sp_key(item):
    track = item.get("track") or {}
    title = track.get("name", "") or ""
    artists = track.get("artists") or []
    artist = artists[0]["name"] if artists else ""
    return normalize_title(f"{title} - {artist}")


# ----------------------------------------------------
# API INIT
# ----------------------------------------------------
def init_apis():
    yt = YTMusic(YTMUSIC_AUTH_FILE)

    sp = spotipy.Spotify(
        auth_manager=SpotifyOAuth(
            client_id=SPOTIFY_CLIENT_ID,
            client_secret=SPOTIFY_CLIENT_SECRET,
            redirect_uri=SPOTIFY_REDIRECT_URI,
            scope="playlist-read-private playlist-modify-private playlist-modify-public",
            open_browser=True,
        )
    )
    return yt, sp


# ----------------------------------------------------
# FETCH ALL ITEMS
# ----------------------------------------------------
def fetch_all_spotify_playlist_items(sp, playlist_id):
    items = []
    limit = 100
    offset = 0
    while True:
        chunk = sp.playlist_items(playlist_id, limit=limit, offset=offset)
        items.extend(chunk["items"])
        if len(chunk["items"]) < limit:
            break
        offset += limit
    return items


def fetch_yt_playlist_tracks(yt, playlist_id):
    # IMPORTANT FIX: ensure we fetch ALL tracks
    pl = yt.get_playlist(playlist_id, limit=9999)
    return pl.get("tracks", [])


# ----------------------------------------------------
# SYNC PLAYLISTS
# ----------------------------------------------------
def sync_playlists(yt, sp):
    header("🔄 Syncing Playlists")

    # -------- Fetch all songs --------
    yt_tracks = fetch_yt_playlist_tracks(yt, YOUTUBE_PLAYLIST_ID)
    sp_tracks = fetch_all_spotify_playlist_items(sp, SPOTIFY_PLAYLIST_ID)

    # -------- Print counts (your requested debug) --------
    print(f"{CYAN}YT Music tracks fetched: {len(yt_tracks)}{RESET}")
    print(f"{CYAN}Spotify tracks fetched: {len(sp_tracks)}{RESET}")

    # -------- Build ID sets --------
    yt_id_set = set(
        t.get("videoId") for t in yt_tracks
        if t.get("videoId")
    )

    sp_id_set = set(
        i.get("track", {}).get("id") for i in sp_tracks
        if i.get("track")
    )

    # -------- Build normalized sets for missing detection --------
    yt_norm_set = {yt_key(t) for t in yt_tracks}
    sp_norm_set = {sp_key(i) for i in sp_tracks}

    # -------- Local cache to avoid Spotify API delay dupes --------
    just_added_spotify = set()

    # ===========================================================
    # YT → SPOTIFY SYNC
    # ===========================================================
    print(f"\n{MAGENTA}{BOLD}▶ Syncing YT → Spotify...{RESET}")
    missing_in_sp = yt_norm_set - sp_norm_set

    for normalized_entry in missing_in_sp:
        print(f"{YELLOW} Searching on Spotify: {normalized_entry}{RESET}")

        res = sp.search(q=normalized_entry, type="track", limit=1)
        if not res.get("tracks", {}).get("items"):
            print(f"{RED}   ❌ Not found on Spotify: {normalized_entry}{RESET}")
            continue

        track = res["tracks"]["items"][0]
        track_id = track.get("id")
        if not track_id:
            print(f"{RED}   ❌ Spotify result missing track ID, skipping.{RESET}")
            continue

        # -------- strict dedupe check --------
        if track_id in sp_id_set or track_id in just_added_spotify:
            print(f"{GREEN}   ✔ Already in Spotify (ID match), skipping{RESET}")
            continue

        # -------- Add track --------
        sp.playlist_add_items(SPOTIFY_PLAYLIST_ID, [track_id])

        # -------- update ID sets immediately --------
        sp_id_set.add(track_id)
        just_added_spotify.add(track_id)

        print(f"{GREEN}   ➕ Added to Spotify: {normalized_entry}{RESET}")

        # small delay to reduce API inconsistency
        time.sleep(0.25)

    # ===========================================================
    # SPOTIFY → YT SYNC
    # ===========================================================
    print(f"\n{MAGENTA}{BOLD}▶ Syncing Spotify → YT Music...{RESET}")
    missing_in_yt = sp_norm_set - yt_norm_set

    for normalized_entry in missing_in_yt:
        title_search = normalized_entry.split("-")[0].strip()
        print(f"{YELLOW} Searching on YTM: {normalized_entry}{RESET}")

        results = yt.search(title_search, filter="songs")
        if not results:
            print(f"{RED}   ❌ Not found on YT Music: {normalized_entry}{RESET}")
            continue

        video_id = results[0].get("videoId")
        if not video_id:
            print(f"{RED}   ❌ YT result missing videoId, skipping.{RESET}")
            continue

        # -------- strict YT dedupe --------
        if video_id in yt_id_set:
            print(f"{GREEN}   ✔ Already in YT (ID match), skipping{RESET}")
            continue

        # -------- Try adding (may be blocked by YT) --------
        try:
            yt.add_playlist_items(YOUTUBE_PLAYLIST_ID, [video_id])
            yt_id_set.add(video_id)
            print(f"{GREEN}   ➕ Added to YT Music: {normalized_entry}{RESET}")
        except YTMusicServerError:
            print(f"{YELLOW}⚠ Skipping restricted YTM song: {normalized_entry}{RESET}")
            continue

    print(f"\n{GREEN}{BOLD}✔ Sync complete! IDs enforced, no duplicates created.{RESET}")


# ----------------------------------------------------
# DUPLICATE DETECTION (ID-only)
# ----------------------------------------------------
def detect_duplicates(yt, sp):
    header("🔍 Detecting Duplicates (ID-based)")

    yt_tracks = fetch_yt_playlist_tracks(yt, YOUTUBE_PLAYLIST_ID)
    sp_tracks = fetch_all_spotify_playlist_items(sp, SPOTIFY_PLAYLIST_ID)

    yt_positions = defaultdict(list)
    for i, t in enumerate(yt_tracks):
        vid = t.get("videoId")
        if vid:
            yt_positions[vid].append(t)

    sp_positions = defaultdict(list)
    for i, item in enumerate(sp_tracks):
        tid = item.get("track", {}).get("id")
        if tid:
            sp_positions[tid].append(item)

    yt_dupes = {vid: lst for vid, lst in yt_positions.items() if len(lst) > 1}
    sp_dupes = {tid: lst for tid, lst in sp_positions.items() if len(lst) > 1}

    print(f"\n{MAGENTA}{BOLD}Spotify duplicates:{RESET}")
    if not sp_dupes:
        print(f"{GREEN} No duplicates on Spotify 🎉{RESET}")
    else:
        for tid, occ in sp_dupes.items():
            name = occ[0]["track"]["name"]
            artist = occ[0]["track"]["artists"][0]["name"]
            print(f"{YELLOW}  {name} - {artist} ({len(occ)} copies){RESET}")

    print(f"\n{MAGENTA}{BOLD}YTM duplicates:{RESET}")
    if not yt_dupes:
        print(f"{GREEN} No duplicates on YTM 🎉{RESET}")
    else:
        for vid, occ in yt_dupes.items():
            name = occ[0].get("title")
            print(f"{YELLOW}  {name} ({len(occ)} copies){RESET}")

    if not (yt_dupes or sp_dupes):
        return

    print(f"\n{CYAN}{BOLD}Delete duplicates?{RESET}")
    print("1) Yes, delete")
    print("2) No")
    choice = input(f"{YELLOW}> {RESET}")

    if choice != "1":
        return

    # --- Remove Spotify dupes ---
    for tid, occ in sp_dupes.items():
        uri = occ[0]["track"]["uri"]
        positions = list(range(1, len(occ)))  # keep 0
        try:
            sp.playlist_remove_specific_occurrences_of_items(
                SPOTIFY_PLAYLIST_ID,
                [{"uri": uri, "positions": positions}],
            )
        except Exception as e:
            print(f"{RED}Error removing Spotify dupes for {tid}: {e}{RESET}")

    # --- Remove YT dupes ---
    for vid, occ in yt_dupes.items():
        try:
            yt.remove_playlist_items(YOUTUBE_PLAYLIST_ID, occ[1:])
        except Exception as e:
            print(f"{RED}Error removing YT dupes for {vid}: {e}{RESET}")

    print(f"\n{GREEN}{BOLD}✔ Duplicates removed.{RESET}")


# ----------------------------------------------------
# MENUS
# ----------------------------------------------------
def main_menu():
    clear_screen()
    header("🎵 YT ↔ Spotify Playlist Sync Tool")
    print(f"{CYAN}1){RESET} Sync playlists")
    print(f"{CYAN}2){RESET} Detect duplicates")
    print(f"{CYAN}3){RESET} Exit\n")
    return input(f"{YELLOW}> {RESET}")


def post_sync_menu():
    print(f"\n{CYAN}{BOLD}Next action?{RESET}")
    print("1) Detect duplicates")
    print("2) Back to menu")
    print("3) Exit\n")
    return input(f"{YELLOW}> {RESET}")


# ----------------------------------------------------
# MAIN LOOP
# ----------------------------------------------------
def main():
    yt, sp = init_apis()

    while True:
        ch = main_menu()
        if ch == "1":
            sync_playlists(yt, sp)
            nxt = post_sync_menu()
            if nxt == "1":
                detect_duplicates(yt, sp)
            elif nxt == "3":
                break

        elif ch == "2":
            detect_duplicates(yt, sp)

        elif ch == "3":
            break

        else:
            print(f"{RED}Invalid choice{RESET}")
            time.sleep(1)


if __name__ == "__main__":
    main()

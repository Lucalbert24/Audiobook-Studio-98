# Guida all'Installazione, Configurazione e Risoluzione Problemi (`v1.0.0-beta.1`)

> For the English installation guide, see **[docs/INSTALL.md](INSTALL.md)** and **[docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md)**.

## 1. Requisiti di Sistema e Compatibilità Hardware

- **Architettura e Sistema Operativo:** Mac con chip Apple Silicon (`arm64`: serie M1, M2, M3, M4) e **macOS 26 o successivo**.
- **Configurazione Consigliata (16 GB+):** **almeno 16 GB di memoria unificata** per generare audiolibri lunghi in modo fluido con il profilo predefinito `Voxtral-4B-TTS-2603-mlx-6bit` (`cache MLX 384 MiB`).
- **Supporto Mac da 8 GB (Profilo Sperimentale Low-Memory a 4-bit):**
  - Audiobook Studio 98 **non impone alcun blocco minimo a 16 GB** (il requisito minimo locale è `8 GB`).
  - Sui Mac da 8 GB vengono eseguite la qualifica hardware sequenziale, le guardie adattive della memoria, il riciclo automatico dei worker ai confini dei checkpoint e il ripristino completo dei lavori interrotti, con possibilità di attivare il profilo opzionale **Low-Memory a 4-bit** (`mlx-community/Voxtral-4B-TTS-2603-mlx-4bit`, `-914 MiB` di picco MLX).
  - In alternativa, un Mac da 8 GB può collegarsi via OpenSSH a un Mac remoto da 16 GB+ senza scaricare alcun modello locale.
  - *Nota:* le prestazioni e il margine di memoria variano in base alla generazione del chip, alla memoria libera disponibile, alle app aperte in background, allo stato energetico/termico e alla complessità del libro.
- **Spazio su Disco:** ~20 GiB liberi sull'host di elaborazione per la prima installazione completa di runtime e modelli (< 200 MB se usato solo come client SSH remoto).

---

## 2. Installazione, Gatekeeper e Scelta della Lingua

1. Scarica `Audiobook-Studio-98-1.0.0-beta.1-macos-arm64.dmg` (oppure `.zip`) e `SHA256SUMS` dalla pagina **GitHub Releases**, quindi verifica l'integrità:
   ```sh
   shasum -a 256 -c SHA256SUMS
   ```
2. Apri il DMG e trascina **Audiobook Studio 98.app** in `/Applications` (oppure estrai lo `.zip` ed esegui `Install Audiobook Studio 98.command`, che archivia automaticamente eventuali versioni precedenti in un `.zip` di rollback).
3. **Nota su Firma Ad-Hoc e macOS Gatekeeper:**
   - La beta pubblica utilizza firma digitale ad-hoc (`codesign --verify --deep --strict`) e **non è notarizzata da Apple** (`notarized: false`).
   - Se al primo avvio macOS mostra un avviso di sicurezza, dopo aver verificato `SHA256SUMS` puoi:
     - Aprire **Impostazioni di Sistema → Privacy e Sicurezza** e fare clic su **Apri comunque**, oppure
     - Rimuovere l'attributo di quarantena da Terminale:
       ```sh
       xattr -dr com.apple.quarantine "/Applications/Audiobook Studio 98.app"
       ```
4. **Selezione della Lingua (`Italiano` / `English`):**
   - Prima della configurazione iniziale, Studio mostra una schermata di scelta della lingua suggerendo automaticamente l'italiano se macOS è in italiano (con fallback in inglese per altre lingue di sistema).
   - La preferenza viene salvata in `~/Library/Application Support/Studio98 Public/ui-preferences.json`.
   - Puoi passare istantaneamente tra **`IT`** ed **`EN`** in qualsiasi momento tramite il selettore nella barra applicazioni Win98 in basso a destra (accanto all'indicatore di stato e all'orologio), senza riavviare l'app e senza interrompere le conversioni in corso.
   - **Indipendenza delle lingue:** un'interfaccia in italiano può generare audiolibri sia in italiano sia in inglese, e viceversa.

---

## 3. Libreria Voci Integrata (Ascolto Immediato Senza Modelli)

Apri la scheda **Libreria Voci (8)** (o clicca su **Libreria Voci (Demo ~2m)…** nella sezione 3) subito dopo il primo avvio:
- Ascolta dimostrazioni letterarie complete di circa due minuti a tempo naturale per tutti gli **8 narratori di produzione**:
  - **Italiano:** `Original`, `Gravitas` (profilo v4-A), `Classic` (profilo v4-D)
  - **Inglese:** `Neutral Male`, `Neutral Female`, `Casual Male`, `Casual Female`, `Cheerful Female`
- Usa i controlli **Riproduci / Pausa**, la barra di ricerca temporale (**Seek**) e il contatore di durata, leggi il brano originale (*La lanterna dell'orologiaio* / *The Clockmaker's Lantern*) e premi **Usa per Audiolibro** per impostare la voce scelta.

---

## 4. Configurazione Locale (`Questo Mac`) e Remota (`OpenSSH`)

### Elaborazione su `Questo Mac`
1. Nel pannello **1. Host di Elaborazione**, seleziona **Questo Mac** e premi **Installa su questo Mac**.
2. Studio installa automaticamente gli strumenti nativi (`ffmpeg`, `pdftotext`, `tesseract`), gli ambienti Python isolati (scaricando e verificando automaticamente `uv` ARM64 se `uv` o `pip` non sono presenti nel sistema) e i modelli Voxtral / Whisper / Qwen3-ASR con ripresa automatica dei download interrotti (`.part` + verifica SHA-256).
3. Sui Mac da 8 GB, se la qualifica a 6-bit raggiunge il limite di memoria, puoi fare clic su **Attiva Low-Memory 4-bit…** per scaricare e qualificare il modello a 4-bit (`~2,37 GiB`).
4. Per sintetizzare audiolibri con le voci italiane **Gravitas** o **Classic**, premi **Installa miglioramenti vocali...** nella sezione 3 e accetta l'installazione opzionale dei pacchetti DSP (`scipy`, `pyloudnorm`, `praat-parselmouth` GPL-3.0) sull'host selezionato.

### Elaborazione su un `Mac Remoto` via OpenSSH
1. Sul Mac remoto Apple Silicon attiva **Impostazioni di Sistema → Generali → Condivisione → Login remoto (SSH)**.
2. Sul Mac client premi **Aggiungi Mac remoto…**, inserisci alias SSH o IP/hostname e premi **1. Verifica SSH**.
3. Controlla l'impronta **Ed25519 (`SHA256:...`)** (e se necessario usa **Copia chiave pubblica SSH di Studio** per aggiungerla a `~/.ssh/authorized_keys` sul Mac remoto).
4. Premi **2. Autorizza chiave e ispeziona Mac remoto** e poi **Configura Mac remoto** (o **Aggiorna a 1.0.0-beta.1** se l'host remoto usava RC18). I lavori, le cache e i modelli esistenti vengono mantenuti intatti.

---

## 5. Creazione Audiolibro, Ispettore Capitoli e Risoluzione Problemi

1. Trascina un file `.epub`, `.pdf` o `.txt` in **2. Libro Sorgente** e apri **Capitoli...** per escludere sezioni, modificare titoli, unire o dividere capitoli.
2. Scegli lingua di narrazione e voce in **3. Lingua di Narrazione e Voce Audiolibro**, quindi premi **Converti in Audiolibro**.
3. Se una conversione viene interrotta, aprila dalla scheda **Libreria Completati → Lavori Fermati o da Revisionare** e premi **Riprendi Lavoro Esistente**: tutti i checkpoint WAV e ASR già verificati vengono riutilizzati.
4. Se alcuni frammenti vengono segnalati dalla doppia verifica ASR, ascoltali direttamente nella finestra di revisione e conferma **Approva Audio Revisionato** per completare l'assemblaggio M4B e la consegna verificata su `~/Desktop`.
5. Per ulteriori dettagli diagnostici, consulta **[docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md)** (i codici errore tecnici e i **Log Tecnici** restano sempre visibili per facilitare l'assistenza).

1. Clone the Repository

2. Set Up Python Environment
  python -m venv .venv
  .venv\Scripts\activate

3. Install Dependencies
   pip install -r requirements.txt

4. Configure Environment Variables
  DATABASE_URL=postgresql://user:password@localhost:5432/your_database
  SECRET_KEY=your_secret_key

5. Set Up and Configure the Database
  ex. CREATE DATABASE your_database;

6. Apply Database Migrations with Alembic
  alembic upgrade head

7. Run the Application
  uvicorn main:app --reload

8. go to http://127.0.0.1:8000/docs for APIs doc

## Offerte Cardmarket e CAPTCHA

`POST /api/scraping/scrape?product_url=...` legge le offerte live e le registra nello storico. Nella modalità predefinita senza finestra, una verifica CAPTCHA termina la chiamata con HTTP 503 e interrompe il lotto. Quando presente, il messaggio include il Ray ID che l’assistenza può cercare nei propri log.

Su un PC con desktop, avvia il backend dalla stessa sessione Windows in cui vuoi vedere Chrome. Per usare la verifica manuale con gli endpoint esistenti, imposta questa variabile prima di avviare o riavviare il processo (adatta la porta a quella usata dal tuo client).

```powershell
$env:CARDMARKET_INTERACTIVE = '1'
.\venv\Scripts\python.exe -m uvicorn main:app --port 8000
```

Se compare il controllo, completalo nella finestra aperta dal backend. Il backend attende fino a 120 secondi e riprende quando vede le offerte del prodotto con i filtri richiesti. Il lotto usa la stessa finestra per i prodotti successivi. Per ogni processo può essere attivo un solo scraping live; un secondo avvio simultaneo segnala `browser_busy` nel lotto o HTTP 409 nella chiamata singola. Per il desktop usa un unico worker. Un eventuale limite HTTP 429 conserva la precedenza sulla verifica manuale.

Se la verifica in Selenium si ripete, apri l’URL esatto nel tuo browser abituale, completa la verifica, applica i filtri desiderati e attendi che siano visibili le righe dei venditori. Salva la pagina come HTML dal browser. Il backend legge URL e filtri da `og:url`, elabora le righe presenti nel file e usa l’orario della cattura per lo storico. L’importazione avviene offline e non scarica immagini. Reinviare la stessa cattura con lo stesso orario conserva una sola rilevazione.

Esempio PowerShell per una pagina appena salvata. Se il file è stato copiato o modificato, imposta `$observedAt` sull’orario originale in UTC.

```powershell
$capture = Get-Item -LiteralPath '.\prodotto.html'
$observedAt = $capture.LastWriteTimeUtc.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/scraping/scrape_html?observed_at=$observedAt" -ContentType 'text/html' -InFile $capture.FullName
```

Per aggiornare un prodotto già in archivio puoi includere il suo URL esatto nel parametro facoltativo `product_url` (codificato nella query). L’API verifica che prodotto e filtri coincidano con il file e conserva la chiave originale dello storico anche se Cardmarket ha riordinato i parametri.

Per eseguire i test offline usa `.\venv\Scripts\python.exe -B -m unittest discover -s tests -v`. Il test di salvataggio usa SQLite in memoria.

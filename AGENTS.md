# AGENTS.md — cardMarketScraper (backend Python)

## Progetto
Backend Python che fa scraping dei dati dal sito di Cardmarket ed espone API.
Lavora solo in questo repository. Non toccare il frontend.

## Struttura
- `main.py`: entry point dell'applicazione.
- `config.py`: configurazione e lettura delle variabili d'ambiente.
- `api/`: route/endpoint. Devono restare sottili: validazione, chiamata alla logica, risposta.
- `schemas/`: schemi di input/output (validazione dati).
- `database/`: modelli e accesso al database.
- `migrations/` e `alembic.ini`: migration Alembic.
- `scraping/`: logica di scraping.
- `utilities/`: funzioni di supporto riusabili.
- `test_main.http`: richieste HTTP manuali di prova.

Rispetta questa struttura ma se serve aggiungi cartelle.

## Ambiente
- Esistono due cartelle `.venv` e `venv`: non crearne altre e non modificarle.
- Dipendenze in `requirements.txt`. Non aggiungere pacchetti senza motivo e se lo fai aggiornalo e dimmelo.
- Non leggere, stampare o modificare `.env` e `environment.env`. Non committare segreti.
- Non installare pacchetti globalmente.

## Git
- Questo è un progetto personale: puoi lavorare direttamente su `main`.
- Non fare push, force push o `git reset --hard` senza mia conferma.
- Non committare `.env`, `.venv`, `venv`.

## Database e migration
- Non modificare i modelli del database senza creare una migration Alembic.
- Non modificare migration già esistenti: creane una nuova.
- Non eseguire `alembic upgrade`/`downgrade` senza mia conferma.
- Il database è PostgreSQL. Non eseguire query distruttive o migration senza conferma.

## Scraping
- Rispetta rate limit e pause tra le richieste: non fare richieste aggressive a Cardmarket.
- Gestisci timeout, errori HTTP e cambi di struttura HTML con eccezioni specifiche.
- Separa il download della pagina dal parsing, così il parsing è testabile con HTML salvato.
- Non inserire cookie, token o credenziali nel codice.

## Convenzioni Python
- Type hints su funzioni e metodi.
- Usa `pathlib`, f-string e context manager (`with`).
- Usa il logger invece di `print()` nel codice di produzione.
- Niente `except Exception` generici che nascondono errori.
- Funzioni piccole con una sola responsabilità.
- Non duplicare logica esistente.

## API
- Non rompere gli endpoint esistenti senza avvisarmi.
- Usa i codici HTTP corretti e non esporre stack trace o dati sensibili.
- Se aggiungi un endpoint, aggiungi un esempio in `test_main.http`.

## Verifica prima di finire

- Se esistono test, eseguili (di solito `python -m pytest`).
- Se è configurato un linter (ad esempio Ruff), eseguilo.
- Se non esistono test per la modifica, dimmelo e proponi quali aggiungere.
- Non dire che una modifica funziona se non l'hai verificata.

## Comunicazione

- Rispondi in italiano, in modo breve.
- A fine lavoro elenca: file modificati, cosa è cambiato, cosa hai verificato, rischi.
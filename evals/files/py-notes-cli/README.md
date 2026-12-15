# notes

A tiny command-line notebook. Notes are kept in a SQLite file (`~/.notes.db`, or `$NOTES_DB`).

    python3 -m notes add "Call the dentist" --tag home
    python3 -m notes list --tag home
    python3 -m notes search dentist
    python3 -m notes rm 1

Run the tests with `python3 -m unittest`.

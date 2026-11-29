# Mingli Maintenance Interface

Global command:

```powershell
mingli-maint help
```

Safe commands:

```powershell
mingli-maint doctor
mingli-maint exam-check
mingli-maint web-status
mingli-maint logs -Tail 120
mingli-maint backup
mingli-maint pre-upgrade
```

Safety boundaries:

- `mingli-maint` does not run `mingli ask` or `mingli chat`.
- It does not invoke `codex exec`.
- `backup` and `pre-upgrade` only copy selected DB/config/profile files into the maintenance backup directory.
- `books.db` is large and is skipped by default. Add `-IncludeBooksDb` only when you really need a full book-index copy.
- Use `pre-upgrade` before changing code, rebuilding indexes, or running risky repair work.

Related files:

- Main script: `./agent\adapters\codex\mingli-maint.ps1`
- Global wrapper: `~\.local\bin\mingli-maint.ps1`
- CMD wrapper: `~\.local\bin\mingli-maint.cmd`

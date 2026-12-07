# Amendment A2 to the phase 8 nowcasting protocol (2026-12-07)

Amends `docs/nowcast_protocol.md` as sealed on 2026-12-07, which stays byte for byte unchanged, amendment A1
(`docs/nowcast_protocol_amendment_01.md`, sealed the same day), also unchanged, and the matching conditions of the
approved plan. It is a dated amendment under section 19. Decided by the author.

**State of the evidence when it was decided.** No phase-8 nowcasting model and no reference mapping had been fitted,
no phase-8 prediction had been scored, no label of 2025 or later had been read by phase-8 code, and neither the
rehearsal nor any live phase-8 emission had started.

## A2.1 Sectigo replaces freetsa.org as the second time-stamping authority

freetsa.org rejected the requests made to it on 2026-12-07 and no stamp of it was obtained for phase 8. The second
authority of phase 8 is now **Sectigo** (`http://timestamp.sectigo.com`). DigiCert stays as the other one.

- Wherever the sealed protocol, A1 or the plan name freetsa.org, or say "both" or "two" time-stamping authorities, the
  two are DigiCert and Sectigo: the stamps of emissions, their retries and deadlines and the daily index (section
  15.2), the rehearsal and day 0 (section 15.3), and the two stamps of section 19.
- Nothing else changes: how many stamps each object needs, when, and what counts as confirmatory stay as written. As
  in A1.2, the pre-registration and A1 remain valid with their DigiCert stamp. Instead of the late freetsa stamp
  announced there, a Sectigo stamp of each is added, recorded as late with its own genTime; its absence blocks
  nothing.
- No freetsa stamp is requested for phase 8 from now on. The receipts of earlier phases are not touched.
- **Chain.** A Sectigo response is accepted only if it verifies against the trust anchor "USERTrust RSA Certification
  Authority" through the intermediates "Sectigo Public Time Stamping CA R41" and "Sectigo Public Time Stamping Root
  R46". The two chain files are kept in `tsa/` of the receipts repository and their SHA-256 in
  `results/phase8/receipts_config.json`.
- **Stated limitation:** verifying these responses needs OpenSSL 3. The LibreSSL 3.3 shipped with macOS rejects
  their signing-certificate attribute.

**How this amendment is sealed.** In the receipts repository, `amendments/A2/manifest.json` holds the SHA-256 of this
file, of the pre-registration manifest and of the A1 manifest. Its stamps are `stamps/digicert/amendment_A2.tsr` and
`stamps/sectigo/amendment_A2.tsr`, both pushed before the rehearsal starts. A fit keeps requiring what A1.2 says.

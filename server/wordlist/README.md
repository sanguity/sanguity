# The recovery phrase's words

`eff-large.txt` is the list the recovery phrase is written in. It is the Electronic Frontier Foundation's large
wordlist, kept exactly as EFF published it, dice numbers and tabs included, so its SHA-256 can be checked against
EFF's own download. Nothing here is fetched by the app: the file was downloaded once, by hand, and committed.

| | |
|---|---|
| Source | [EFF's large wordlist](https://www.eff.org/dice), `https://www.eff.org/files/2016/07/18/eff_large_wordlist.txt` |
| Fetched | 2026-12-12 |
| Lines | 7,776, each a five-digit dice number (1-6), a tab and a word |
| SHA-256 | `addd35536511597a02fa0a9ff1e5284677b8883b83e986e43f15a3db996b903e` |
| Use | the recovery phrase for off-site copies (`server/offsite.py`): 16 random bytes written as 10 of these words |

Check it: `curl -sL https://www.eff.org/files/2016/07/18/eff_large_wordlist.txt | sha256sum` gives the SHA-256 above.

The list is used under the [Creative Commons Attribution 3.0](https://creativecommons.org/licenses/by/3.0/us/)
licence (CC BY 3.0), © Electronic Frontier Foundation. It is unchanged.

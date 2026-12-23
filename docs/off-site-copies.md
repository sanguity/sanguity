# Off-site copies

**Settings → Install → Backups → Off-site copies** (admins) sends a copy of every backup to storage you choose:
S3-compatible storage (Backblaze B2, Cloudflare R2, Amazon S3, Wasabi or MinIO), or a WebDAV folder (Nextcloud,
ownCloud, a NAS; [below](#a-webdav-folder)). Each copy is encrypted again before it leaves, with a
key made from this install's own, so the storage sees only file names (the backup's date and time), sizes and when
they arrived. Off-site copies hold every profile on the server. The storage's address is the one host this contacts,
listed under Outside connections, Off-site backups, whose switch turns it off.

- **Setting up** takes three steps. *Where:* for S3, the storage's address alone (like `https://s3.us-west-004.backblazeb2.com`;
  `auto` as the region for Cloudflare R2), the bucket, a folder within it, and an access key. **Test connection**
  writes, lists and reads a small test file, deletes it too (unless “My storage does” is chosen), and says whether
  the bucket has object lock, or that it couldn't tell (Sanguity then won't lock copies there); nothing is saved
  until a test of those values has passed (a test with "My storage does" counts only for saving that). For WebDAV,
  the folder's URL, a folder within it, a user name and a password. An S3
  key needs permission to write, list, read and delete in that folder, or no
  permission to delete with "My storage does" (below). *The recovery phrase:* ten words that get the key back
  if this server is lost (or keep the key file yourself instead, below). *How often and how long:* below. **Start
  sending** asks you to confirm it's you, then sends the newest backup at once.
- **The recovery phrase or the key file.** Your backups open only with this install's key. With the phrase (the
  default), the key is kept at the storage in a key envelope that only the phrase opens; write the words down, or
  print or download the recovery sheet, and keep them somewhere other than this server. The page asks for two of
  them back before it keeps the phrase, and never shows it again. **New recovery phrase** makes another; once it's
  confirmed, the key envelope is written under it and this server keeps only the new one. Envelopes the storage still
  holds under the old phrase (still locked, older versions the storage keeps, or any with “My storage does”) open with
  the old phrase until they're deleted. Choosing to keep the key file yourself first deletes this server's key
  envelopes from the storage, then forgets the phrase. Until the deleting has finished the phrase stays kept, the card
  says so, and it's tried again every hour; any envelope that is still locked, or left because the storage deletes
  old copies itself, is named on the card with the reason, tried again at each look, and still opens with the old phrase
  until it is gone. Once none is left, the key file is the only way to open the copies. If the storage can't be reached
  any more, **Change where** is allowed after that, and the card says the envelopes stay at the earlier place. If someone may hold both an envelope and the words, rotate the key ([Encryption at rest](../README.md#encryption-at-rest), Rotate the key).
- **How often and how long.** Every backup, or the newest once a day or once a week; the newest of each of the last
  7 days, 4 weeks and 12 months are kept (each count can be changed). **Who deletes old copies:** Sanguity, or "My
  storage does", where Sanguity never deletes a copy there: set a lifecycle rule at the storage and give Sanguity a
  key without permission to delete in a bucket that keeps older versions (such a key can still write over a copy),
  which keeps copies safe even from someone who takes over this server (S3; for WebDAV, below). **Lock each
  copy for (days):** object lock, on a bucket made with it on (S3 only); a locked copy can't be deleted by anyone
  until its lock ends.
- **Checks.** Monthly by default (or weekly, or never), the newest copy is downloaded and test-restored into a
  temporary folder; **Check** beside a copy does it now. **Bring back** puts a copy back as a backup on this server.
  The card says when a send failed, a check found a copy not good, or a copy has gone from the storage, and
  "late" shows beside Backups in the sidebar.
- **Turning off** keeps the copies, the storage's sign-in and the phrase, so turning on again carries on (the copies stay at that
  storage, named in the dialog, and Sanguity no longer deletes old ones there); or deletes
  every copy and this server's key envelopes there, except what's still locked, and forgets both (not offered with "My
  storage does"). Locked copies and envelopes stay until their lock ends, and the card says how many are left. **Change where** doesn't delete what is at the
  earlier place either: the page says how many copies are still there, and the delete-a-profile dialog says records stay in them
  until they're deleted at that storage. Where the storage keeps older
  versions of files (Backblaze B2 does unless told not to), a deleted copy or key envelope stays there as an older version
  until the storage's own rule removes it.

Each provider's own settings are in [off-site-storage.md](off-site-storage.md). Getting the records back on a new machine
is in the README: [Recovering on a new machine](../README.md#recovering-on-a-new-machine).

## A WebDAV folder

- **Address:** the folder's own URL, like `https://cloud.example.com/remote.php/dav/files/alice` (Nextcloud: Files →
  Files settings shows it as WebDAV), and a folder within it (`sanguity`), made if it isn't there. `http://` works only for a
  server on your local network. Give Sanguity a folder of its own: one with thousands of other
  files can't be listed.
- **Sign-in:** a user name and a password. On Nextcloud and ownCloud make an app password for it (in its own security settings),
  so it can be revoked on its own and works with two-factor sign-in.
- **What the server must allow:** creating, listing, reading, renaming and deleting files, and saying when each was last
  changed. Each file goes up under a temporary name (`sanguity-sending-….sge`), its size is checked, and it's renamed
  once it's whole, so an upload cut short never replaces a good copy. **Test connection** tries each of these, but with a
  small file.
- **Upload size limit:** each copy is sent as one upload. The server, and any reverse proxy before it, must take a file as
  large as your largest backup, and wait long enough for it (nginx: `client_max_body_size` and its timeouts; for
  Nextcloud, PHP's and the web server's time limits). A refused or broken upload is said on the card.
- **No object lock:** WebDAV has none, so copies can't be locked. With "My storage does" the server needs a rule of its own
  that deletes old copies, and old key envelopes with them. An account that can rename files can usually delete them too, so
  unlike an S3 key without permission to delete in a bucket that keeps older versions, this doesn't protect copies from someone who takes over this server.
- **The trash bin:** what Sanguity deletes on Nextcloud or ownCloud goes to the account's trash bin and counts toward its
  space until it's emptied. That includes key envelopes under an old recovery phrase, which the old phrase still opens:
  after changing the phrase because someone else may have it, empty the trash bin too.
- **A stopped upload:** if this server stops in the middle of one, the temporary file stays there until the next copy
  is sent.

# Settings for off-site storage

Where to find what **Settings → Install → Backups → Off-site copies** asks for, provider by provider. The examples use a
bucket `my-sanguity` and the folder `sanguity`. Providers are in alphabetical order. None is favoured, and most charge for
storage: see their own pages. Providers change their screens: when a step here doesn't match, theirs is right.

## What every storage needs

- **A private bucket or folder for Sanguity alone.**
- **A key or account of its own,** limited to that bucket or folder.
- **Permission to** write, list and read, and to delete unless "My storage does" is chosen. **Test connection** tries each one.
- **If the bucket keeps older versions,** a deleted copy stays as an older version, and still counts as storage used, until a
  rule at the storage removes it.
- **With "My storage does",** the storage's own rule decides alone:
  - Every copy sent is kept for the days the rule says. The daily, weekly and monthly counts aren't used.
  - The rule must cover the whole folder (`sanguity/`), key envelopes too. Sanguity writes the envelope again every few days, so
    the rule never takes the current one while the server is sending.
  - **Key envelopes written under a recovery phrase you then turned off stay until the rule removes them.** The card names how
    many are still there; Sanguity doesn't delete them with this choice, and the old phrase still opens them until they go.
  - **If this server is lost, the rule keeps deleting.** The copies and the key envelope go once they reach that age, so choose
    enough days to notice and recover. The examples use 90.
  - **A key that can't delete can still write over a copy.** In a bucket that keeps older versions, the copy written over stays
    as an older version until the rule removes it, so keep versions on.
- **Locking copies:** a lock can't be ended early by anyone, and a locked copy is paid for until it ends. Try a few days first.
  When Test connection couldn't tell whether the bucket has object lock, Sanguity won't lock copies there.

## Amazon S3

- **Address:** `https://s3.<region>.amazonaws.com`, like `https://s3.eu-west-1.amazonaws.com`. **Region:** the bucket's.
  **Addressing:** Virtual host, or Path for a bucket with a dot in its name.
- **Key:** an access key of an IAM user that has only this policy:

  ```json
  {
    "Version": "2012-10-17",
    "Statement": [
      {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": "arn:aws:s3:::my-sanguity",
       "Condition": {"StringLike": {"s3:prefix": "sanguity/*"}}},
      {"Effect": "Allow", "Action": ["s3:ListBucketMultipartUploads", "s3:GetBucketObjectLockConfiguration"],
       "Resource": "arn:aws:s3:::my-sanguity"},
      {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
       "Resource": "arn:aws:s3:::my-sanguity/sanguity/*"}
    ]
  }
  ```

  To lock copies, add `s3:PutObjectRetention` to the last list. Test connection can't check this one: without it, sending
  fails with “its key doesn't have permission”. For "My storage does", take out `s3:DeleteObject`.
- **For "My storage does":** turn versions on in the bucket's **Properties** tab, under **Bucket Versioning**. Then on its
  **Management** tab, **Create lifecycle rule**, limited to the prefix `sanguity/`: expire current versions 90 days after creation,
  permanently delete noncurrent versions after 30 days, and delete incomplete multipart uploads after 7 days.
- **If the bucket keeps versions** (one with Object Lock does) and Sanguity deletes: a rule that permanently deletes noncurrent
  versions after 1 day.

Checked against Amazon's pages on 2026-12-22: [permissions](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-with-s3-policy-actions.html),
[versions](https://docs.aws.amazon.com/AmazonS3/latest/userguide/manage-versioning-examples.html),
[lifecycle rules](https://docs.aws.amazon.com/AmazonS3/latest/userguide/how-to-set-lifecycle-configuration-intro.html),
[Object Lock](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html),
[addresses](https://docs.aws.amazon.com/AmazonS3/latest/userguide/VirtualHosting.html). Not tried there yet.

## Backblaze B2

- **Address:** `https://` and the bucket's **Endpoint**, shown when it's made and in the list of buckets, like
  `https://s3.us-west-004.backblazeb2.com`. **Region:** the part after `s3.`, here `us-west-004`. **Addressing:** Path.
- **Key:** **Application Keys**, **Add a New Application Key**: this bucket only, **Read and Write**, file name prefix `sanguity/`. The
  keyID is the access key ID and the applicationKey, shown once, is the secret key. The master key doesn't work here.
- **B2 keeps every version unless told not to.** When Sanguity deletes old copies, open the bucket's **Lifecycle Settings** and
  choose **Keep only the last version of the file**, or deleted copies stay and are charged for.
- **For "My storage does":** make a key without `deleteFiles` with Backblaze's command line, `b2 key create`:

  ```sh
  b2 key create --bucket my-sanguity --name-prefix sanguity/ sanguity-backups listFiles,readFiles,writeFiles
  ```

  In **Lifecycle Settings**, use a custom rule: prefix `sanguity/`, days from uploading to hiding 90, days from hiding to deleting
  30. Such a key can still hide a copy or write over it, but not remove it: the 30 days are the time to notice.
- **To lock copies:** turn Object Lock on for the bucket. It can't be turned off again. A key made with the command also needs
  `readBucketRetentions,writeFileRetentions`. Test connection can't check the second one: without it, sending fails with “its key
  doesn't have permission”.

Checked against Backblaze's pages on 2026-12-22: [address](https://www.backblaze.com/docs/cloud-storage-call-the-s3-compatible-api),
[buckets](https://www.backblaze.com/docs/cloud-storage-create-and-manage-buckets),
[making a key](https://www.backblaze.com/docs/cloud-storage-create-and-manage-app-keys),
[what a key needs](https://www.backblaze.com/docs/cloud-storage-s3-compatible-app-keys),
[lifecycle rules](https://www.backblaze.com/docs/cloud-storage-lifecycle-rules),
[Object Lock](https://www.backblaze.com/docs/cloud-storage-object-lock),
[the command](https://b2-command-line-tool.readthedocs.io/en/master/subcommands/key_create.html). Not tried there yet.

## Cloudflare R2

- **Address:** `https://<account id>.r2.cloudflarestorage.com`, or for a bucket made in a jurisdiction that one's own, like
  `https://<account id>.eu.r2.cloudflarestorage.com` for the EU. **Region:** `auto`. **Addressing:** Path.
- **Key:** on the R2 overview, **Manage** beside API Tokens, **Create Account API token**, **Object Read & Write**, this bucket only.
  Copy the access key ID and the secret access key: the secret is shown once.
- **"Lock each copy for" can't be used:** R2 has no S3 object lock. Test connection should say it couldn't tell, and pass.
- **For "My storage does":** Cloudflare's page lists no permission to write without deleting, so protect the copies with a bucket
  lock instead. On the bucket's **Settings** tab:
  - under **Bucket lock rules**, **Add rule**: prefix `sanguity/sanguity-backup-`, 90 days. Not the whole folder: Sanguity must be
    able to rewrite the key envelope beside the copies;
  - under **Object Lifecycle Rules**, **Add rule**: prefix `sanguity/`, delete after 91 days.

  The key envelope isn't covered by the lock, so keep a copy of the key file too. A copy that's there already can't be sent
  again: **Send the newest now** then says the storage refused it, and the copy there stays as it was.

Checked against Cloudflare's pages on 2026-12-22: [tokens and addresses](https://developers.cloudflare.com/r2/api/tokens/),
[what its S3 supports](https://developers.cloudflare.com/r2/api/s3/api/),
[lifecycle rules](https://developers.cloudflare.com/r2/buckets/object-lifecycles/),
[bucket locks](https://developers.cloudflare.com/r2/buckets/bucket-locks/). Not tried there yet.

## Hetzner Storage Box

- **Storage:** WebDAV folder. In Hetzner's console, turn on WebDAV for the box (**Change settings**) and for the sub-account made
  for Sanguity, and **External Reachability** for both when Sanguity runs outside Hetzner's network. A sub-account has access
  settings of its own. It can take a few minutes.
- **Address:** `https://uXXXXX-subX.your-storagebox.de`, with a sub-account made for Sanguity: it sees only its own folder. A CNAME of
  your own doesn't work.
- **User name and password:** the sub-account's.
- **The free space** Test connection reports may be wrong: Hetzner says WebDAV doesn't report it reliably.
- **No lock:** WebDAV has none. The box's snapshots, taken by hand or automatically, keep its earlier states. They're kept on the box
  and use its space.

Checked against Hetzner's pages on 2026-12-22: [WebDAV](https://docs.hetzner.com/storage/storage-box/access/access-webdav),
[sub-accounts and snapshots](https://docs.hetzner.com/storage/storage-box/general),
[a sub-account's access settings](https://docs.hetzner.cloud/reference/hetzner). Not tried there yet.

## Nextcloud

- **Storage:** WebDAV folder. **Address:** in Nextcloud, **Files settings**, under **WebDAV**. It looks like
  `https://cloud.example.com/remote.php/dav/files/alice`.
- **User name and password:** your user name, and an app password made at the bottom of **Security** in your personal settings. It's
  needed with two-factor sign-in and can be revoked on its own.
- **Large backups:** each copy is one upload. For these, Nextcloud's manual says the time limits of PHP and the web server decide.
  - Apache newer than 2.4.53 refuses more than 1 GiB unless `LimitRequestBody` is changed.
  - For nginx the manual names `client_max_body_size` and `fastcgi_read_timeout`.
- **The trash bin** keeps what Sanguity deletes: see [A WebDAV folder](off-site-copies.md#a-webdav-folder).

Checked against Nextcloud's manuals on 2026-12-22: [WebDAV](https://docs.nextcloud.com/server/stable/user_manual/en/files/access_webdav.html),
[app passwords](https://docs.nextcloud.com/server/stable/user_manual/en/session_management.html),
[large uploads](https://docs.nextcloud.com/server/stable/admin_manual/configuration_files/big_file_upload_configuration.html). Not tried there yet.

## Wasabi

- **Address:** `https://s3.<region>.wasabisys.com`, like `https://s3.eu-central-1.wasabisys.com`. **Region:** the bucket's.
  **Addressing:** Path.
- **Key:** an access key of a sub-user with programmatic access and a policy like Amazon's above. Wasabi's pages don't confirm each
  of its actions: Test connection tells.
- **For "My storage does":** turn versions on under **Versioning** in the bucket's **Settings**. Then there, the **Lifecycle** tab,
  **Create New Rule**: prefix `sanguity/`, expire current versions after 90 days, permanently delete noncurrent versions after 30,
  delete incomplete multipart uploads after 7.
- **To lock copies:** turn on Object Lock, and the versioning it needs, while making the bucket. It can't be added later.
- **Deleting early:** Wasabi has a minimum storage time, and charges for a file deleted sooner as if it had stayed. Daily copies that
  Sanguity deletes after a week can fall under it.

Checked against Wasabi's pages on 2026-12-22: [addresses](https://docs.wasabi.com/docs/what-are-the-service-urls-for-wasabi-s-different-storage-regions),
[sub-users and keys](https://docs.wasabi.com/docs/creating-a-user-account-and-access-key),
[policies](https://docs.wasabi.com/docs/creating-a-policy),
[versions](https://docs.wasabi.com/docs/bucket-versioning-enabledisable),
[lifecycle rules](https://docs.wasabi.com/docs/lifecycle),
[Object Lock](https://docs.wasabi.com/docs/immutability-compliance-and-object-locking),
[minimum storage time](https://docs.wasabi.com/docs/how-does-wasabis-minimum-storage-duration-policy-work). Not tried there yet.

## Other storage

Any S3-compatible storage or WebDAV server may work: **Test connection** says. Sanguity's own tests recover a server from copies in
MinIO. For WebDAV, [A WebDAV folder](off-site-copies.md#a-webdav-folder) says what the server must allow.

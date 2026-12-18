"""Off-site backups (#156), slice 3: the off-site thread. So far its permit: Outside connections' kind "offsite" (switch
outside.offsite), allowing the storage an admin set up and no other host.
"""
from . import net, offsite_s3, outside, settings

PURPOSE = outside.OFFSITE   # the permit's purpose: Outside connections' kind "offsite"


def url():
    """The storage's address as requests go to it ("https://host[:port]/", the bucket's own name first with virtual-host
    addressing), from the install's settings as they are now; None while off-site copies don't go to S3."""
    v = settings.install_value
    endpoint, bucket = v("offsite.endpoint"), v("offsite.bucket")
    if v("offsite.kind") != "s3" or not endpoint or not offsite_s3.bucket_name_ok(bucket):
        return None
    scheme = endpoint.split("://", 1)[0].lower()
    host = net.host_of(endpoint)
    if v("offsite.addressing") == "virtual":
        host = f"{bucket}.{host}"
    return f"{scheme}://{host}/"


def hosts():
    """The host off-site copies may go to (read before each request), or none while they're off."""
    u = url()
    return {net.host_of(u)} if u else set()


def permit(db, who=None, ip=None, actor=None):
    """The off-site storage's permit: its host alone, each contact recorded (outside.record) by its host."""
    return net.Permit(PURPOSE, hosts, lambda host, purpose: outside.record(db, None, host, purpose, who, ip, actor))

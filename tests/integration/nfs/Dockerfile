# The lab needs a current NFS-Ganesha: the 4.3 and 6.5 releases in Debian's
# stable lines fail NFS 4.1 attribute reads from Linux 7.0 clients with a remote
# I/O error. Debian testing carries a current release and, unlike unstable,
# only receives packages once they are installable.
FROM debian:testing@sha256:c240b815979ec685c62bcab142767b8b4fef7599f333e648b5373aebff20e781
# Package mirrors drop connections now and then; retry instead of failing the whole run.
RUN echo 'Acquire::Retries "5";' > /etc/apt/apt.conf.d/80-retries
RUN apt-get update && apt-get install -y --no-install-recommends nfs-ganesha nfs-ganesha-vfs rpcbind \
    && rm -rf /var/lib/apt/lists/* && mkdir -p /run/ganesha /export /var/lib/nfs/ganesha
COPY ganesha.conf /etc/ganesha/ganesha.conf
CMD ["/bin/sh", "-c", "rpcbind -w && exec /usr/bin/ganesha.nfsd -F -L /dev/stdout -f /etc/ganesha/ganesha.conf"]

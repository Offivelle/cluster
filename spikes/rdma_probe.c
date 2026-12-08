// Risk test (e), part 4: where does RDMA connection setup fail on this Mac?
// Usage: spikes/rdma_probe <device, e.g. rdma_en3>
// Build: clang -O1 -o spikes/results/rdma_probe spikes/rdma_probe.c -lrdma
// Opens one RDMA device, prints what the port reports, and tries the first setup step
// (moving a connection to INIT) with several settings, printing the exact error each time.
// Read-only apart from creating and destroying its own test connection.
#include <errno.h>
#include <infiniband/verbs.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void try_init(struct ibv_pd *pd, struct ibv_cq *cq, enum ibv_qp_type type, int port, int pkey,
                     int access, const char *what) {
    struct ibv_qp_init_attr ia = {.send_cq = cq, .recv_cq = cq, .qp_type = type,
                                  .cap = {.max_send_wr = 16, .max_recv_wr = 16, .max_send_sge = 1, .max_recv_sge = 1}};
    errno = 0;
    struct ibv_qp *qp = ibv_create_qp(pd, &ia);
    if (!qp) {
        printf("%-34s create_qp FAILED errno=%d (%s)\n", what, errno, strerror(errno));
        return;
    }
    struct ibv_qp_attr a = {.qp_state = IBV_QPS_INIT, .pkey_index = pkey, .port_num = port,
                            .qp_access_flags = access};
    int mask = IBV_QP_STATE | IBV_QP_PKEY_INDEX | IBV_QP_PORT | IBV_QP_ACCESS_FLAGS;
    errno = 0;
    int rc = ibv_modify_qp(qp, &a, mask);
    printf("%-34s qpn=0x%06x modify INIT rc=%d errno=%d (%s)\n", what, qp->qp_num, rc, errno,
           rc ? strerror(rc > 0 ? rc : errno) : "ok");
    ibv_destroy_qp(qp);
}

int main(int argc, char **argv) {
    if (argc < 2) { fprintf(stderr, "usage: %s <rdma device>\n", argv[0]); return 2; }
    int n = 0;
    struct ibv_device **list = ibv_get_device_list(&n);
    struct ibv_device *dev = NULL;
    for (int i = 0; i < n; i++) if (!strcmp(ibv_get_device_name(list[i]), argv[1])) dev = list[i];
    if (!dev) { fprintf(stderr, "no device %s\n", argv[1]); return 1; }
    struct ibv_context *ctx = ibv_open_device(dev);
    if (!ctx) { perror("open_device"); return 1; }

    struct ibv_device_attr da;
    if (!ibv_query_device(ctx, &da))
        printf("device: max_qp=%d max_cq=%d max_mr=%d max_pd=%d max_qp_wr=%d phys_ports=%d\n",
               da.max_qp, da.max_cq, da.max_mr, da.max_pd, da.max_qp_wr, da.phys_port_cnt);
    struct ibv_port_attr pa;
    errno = 0;
    int qrc = ibv_query_port(ctx, 1, &pa);
    if (!qrc)
        printf("port 1: state=%d lid=0x%x sm_lid=0x%x max_mtu=%d active_mtu=%d gid_tbl_len=%d pkey_tbl_len=%d "
               "speed=%d width=%d link_layer=%d\n", pa.state, pa.lid, pa.sm_lid, pa.max_mtu, pa.active_mtu,
               pa.gid_tbl_len, pa.pkey_tbl_len, pa.active_speed, pa.active_width, pa.link_layer);
    else
        printf("query_port rc=%d errno=%d\n", qrc, errno);
    union ibv_gid gid;
    if (!ibv_query_gid(ctx, 1, 0, &gid)) {
        printf("gid[0]: ");
        for (int i = 0; i < 16; i++) printf("%02x%s", gid.raw[i], i % 2 && i < 15 ? ":" : "");
        printf("\n");
    }

    errno = 0;
    struct ibv_pd *pd = ibv_alloc_pd(ctx);
    if (!pd) { printf("alloc_pd FAILED errno=%d (%s)\n", errno, strerror(errno)); return 1; }
    struct ibv_cq *cq = ibv_create_cq(ctx, 32, NULL, NULL, 0);
    if (!cq) { printf("create_cq FAILED errno=%d (%s)\n", errno, strerror(errno)); return 1; }
    printf("alloc_pd ok, create_cq ok\n");

    const char *mode = argc > 2 ? argv[2] : "all";
    if (!strcmp(mode, "plain")) { try_init(pd, cq, IBV_QPT_UC, 1, 0, 0, "plain"); return 0; }
    if (!strcmp(mode, "mr")) {
        // spikes/rdma_probe <dev> mr [size] [offset] [access] [order: mr-first|qp-first]
        static char area[1 << 22] __attribute__((aligned(1 << 16)));
        size_t size = argc > 3 ? strtoul(argv[3], NULL, 0) : 4096;
        size_t offset = argc > 4 ? strtoul(argv[4], NULL, 0) : 0;
        int access = argc > 5 ? (int)strtol(argv[5], NULL, 0) : IBV_ACCESS_LOCAL_WRITE;
        int qp_first = argc > 6 && !strcmp(argv[6], "qp-first");
        struct ibv_qp *qp = NULL;
        if (qp_first) {
            struct ibv_qp_init_attr ia = {.send_cq = cq, .recv_cq = cq, .qp_type = IBV_QPT_UC,
                                          .cap = {.max_send_wr = 16, .max_recv_wr = 16, .max_send_sge = 1, .max_recv_sge = 1}};
            qp = ibv_create_qp(pd, &ia);
            struct ibv_qp_attr a = {.qp_state = IBV_QPS_INIT, .pkey_index = 0, .port_num = 1};
            int rc = qp ? ibv_modify_qp(qp, &a, IBV_QP_STATE | IBV_QP_PKEY_INDEX | IBV_QP_PORT | IBV_QP_ACCESS_FLAGS) : -1;
            printf("qp-first INIT rc=%d (%s)\n", rc, rc ? strerror(rc > 0 ? rc : errno) : "ok");
        }
        errno = 0;
        struct ibv_mr *mr = ibv_reg_mr(pd, area + offset, size, access);
        printf("reg_mr size=%zu offset=%zu access=0x%x: %s", size, offset, access, mr ? "ok" : strerror(errno));
        if (mr) printf(" lkey=0x%x rkey=0x%x", mr->lkey, mr->rkey);
        printf("\n");
        if (!qp_first) try_init(pd, cq, IBV_QPT_UC, 1, 0, 0, "after reg_mr");
        return 0;
    }
    if (!strcmp(mode, "pingpong")) {
        static char page[16384] __attribute__((aligned(16384)));
        struct ibv_mr *mr = ibv_reg_mr(pd, page, 4096, IBV_ACCESS_LOCAL_WRITE);
        struct ibv_cq *big = ibv_create_cq(ctx, 501, NULL, NULL, 0);
        printf("reg_mr %s, cq(501) %s\n", mr ? "ok" : "FAILED", big ? "ok" : "FAILED");
        struct ibv_qp_init_attr ia = {.send_cq = big, .recv_cq = big, .qp_type = IBV_QPT_UC,
                                      .cap = {.max_send_wr = 1, .max_recv_wr = 500, .max_send_sge = 1, .max_recv_sge = 1}};
        struct ibv_qp *qp = ibv_create_qp(pd, &ia);
        if (!qp) { printf("create_qp FAILED errno=%d\n", errno); return 1; }
        struct ibv_qp_attr a = {.qp_state = IBV_QPS_INIT, .pkey_index = 0, .port_num = 1, .qp_access_flags = 0};
        int rc = ibv_modify_qp(qp, &a, IBV_QP_STATE | IBV_QP_PKEY_INDEX | IBV_QP_PORT | IBV_QP_ACCESS_FLAGS);
        printf("pingpong-like INIT rc=%d (%s)\n", rc, rc ? strerror(rc) : "ok");
        return 0;
    }
    try_init(pd, cq, IBV_QPT_UC, 1, 0, 0, "UC port1 pkey0 access=0");

    // ibv_uc_pingpong registers its buffer before creating its connection.
    static char buf[1 << 22] __attribute__((aligned(16384)));
    size_t sizes[] = {4096, 16384, 1 << 20, sizeof buf};
    for (unsigned i = 0; i < sizeof sizes / sizeof *sizes; i++) {
        errno = 0;
        struct ibv_mr *mr = ibv_reg_mr(pd, buf, sizes[i], IBV_ACCESS_LOCAL_WRITE);
        char what[64];
        snprintf(what, sizeof what, "after reg_mr %zu B (%s)", sizes[i], mr ? "ok" : strerror(errno));
        if (!mr) { printf("%-34s errno=%d\n", what, errno); continue; }
        try_init(pd, cq, IBV_QPT_UC, 1, 0, 0, what);
        ibv_dereg_mr(mr);
    }
    {
        struct ibv_mr *mr = ibv_reg_mr(pd, buf, 4096, IBV_ACCESS_LOCAL_WRITE);
        struct ibv_cq *big = ibv_create_cq(ctx, 501, NULL, NULL, 0);
        printf("pingpong-like: reg_mr %s, cq(501) %s\n", mr ? "ok" : "FAILED", big ? "ok" : "FAILED");
        if (big) try_init(pd, big, IBV_QPT_UC, 1, 0, 0, "mr + cq(501)");
        if (big) ibv_destroy_cq(big);
        if (mr) ibv_dereg_mr(mr);
    }
    try_init(pd, cq, IBV_QPT_UC, 1, 0, IBV_ACCESS_REMOTE_WRITE, "UC port1 pkey0 remote_write");
    try_init(pd, cq, IBV_QPT_UC, 1, 0, IBV_ACCESS_LOCAL_WRITE, "UC port1 pkey0 local_write");
    try_init(pd, cq, IBV_QPT_RC, 1, 0, 0, "RC port1 pkey0 access=0");
    try_init(pd, cq, IBV_QPT_UD, 1, 0, 0, "UD port1 pkey0 access=0");

    ibv_destroy_cq(cq);
    ibv_dealloc_pd(pd);
    ibv_close_device(ctx);
    ibv_free_device_list(list);
    return 0;
}

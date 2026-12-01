/* SPDX-License-Identifier: GPL-2.0-or-later */
#include "qemu/osdep.h"
#include "verb_catalog.h"
#include "v0_bitvars_catalog.h"
#include "qapi/error.h"
#include "qobject/qdict.h"
#include "qobject/qjson.h"
#include "qobject/qlist.h"
#include "qobject/qnum.h"
#include "qobject/qbool.h"
#include "qobject/qstring.h"
#include "resources.h"
#include "actor_catalog.h"
#include "actor_elevation_catalog.h"
#include "room_owned_catalog.h"
#include "full_resource_catalog.h"
#include "actor_costume_catalog.h"
#include "actor_geometry_catalog.h"
#include "actor_presentation_catalog.h"
#include "actor_show_scale_catalog.h"
#include "actor_v0_catalog.h"
#include "object_context_catalog.h"
#include "audio_catalog.h"
#include "camera_catalog.h"
#include "ui_catalog.h"
#include "text_catalog.h"
#include "dialog_catalog.h"

#define SCUMM_MANIFEST_MAX (2u * 1024u * 1024u)
#define SCUMM_RESOURCE_MIN 4u
#define SCUMM_RESOURCE_MAX 65535u
#define SCUMM_BANK_MAX (64u * 1024u * 1024u)

static const char *const resource_names[SCUMM_RESOURCE_TYPES] = {
    "costume", "room", "script", "sound",
};

void scumm_resource_bank_free(ScummResourceBank *bank)
{
    unsigned type, id;

    if (!bank) {
        return;
    }
    for (type = 0; type < SCUMM_RESOURCE_TYPES; type++) {
        for (id = 0; id < SCUMM_RESOURCE_SLOTS; id++) {
            g_free(bank->bytes[type][id]);
        }
    }
    g_free(bank);
}

/* Pin every directory with an fd and refuse links at every step. Relative
 * resource paths have no empty, dot, or parent components. The user-supplied
 * manifest path may have dot components, but never parent components. */
static int open_relative_file(int base_fd, const char *path, bool allow_dot,
                              int *parent_fd, Error **errp)
{
    g_autofree char *copy = NULL;
    char *part, *slash;
    const unsigned char *p;
    int dir_fd = -1, next_fd, fd = -1;

    if (!path || !*path || path[0] == '/' || !g_utf8_validate(path, -1, NULL)) {
        error_setg(errp, "SCUMM resource path must be a nonempty relative path");
        return -1;
    }
    for (p = (const unsigned char *)path; *p; p++) {
        if (*p < 0x20 || *p == 0x7f || *p == '\\') {
            error_setg(errp, "SCUMM resource path contains a forbidden character");
            return -1;
        }
    }
    copy = g_strdup(path);
    /* Validate the entire path before opening any of its components. */
    part = copy;
    do {
        slash = strchr(part, '/');
        if (slash) {
            *slash = 0;
        }
        if (!*part || !strcmp(part, "..") ||
            (!allow_dot && !strcmp(part, "."))) {
            error_setg(errp, "SCUMM resource path has an unsafe component");
            return -1;
        }
        if (slash) {
            *slash = '/';
            part = slash + 1;
        }
    } while (slash);

    dir_fd = openat(base_fd, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC |
                    O_NOFOLLOW);
    if (dir_fd < 0) {
        error_setg_errno(errp, errno, "Cannot open SCUMM resource directory");
        return -1;
    }
    part = copy;
    while ((slash = strchr(part, '/'))) {
        *slash = 0;
        next_fd = openat(dir_fd, part, O_RDONLY | O_DIRECTORY | O_CLOEXEC |
                        O_NOFOLLOW);
        if (next_fd < 0) {
            error_setg_errno(errp, errno,
                             "Cannot traverse SCUMM resource directory");
            goto out;
        }
        close(dir_fd);
        dir_fd = next_fd;
        part = slash + 1;
    }
    /* O_NONBLOCK prevents a FIFO from hanging before fstat rejects it. */
    fd = openat(dir_fd, part, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) {
        error_setg_errno(errp, errno, "Cannot open SCUMM resource file");
        goto out;
    }
    if (parent_fd) {
        *parent_fd = dir_fd;
        dir_fd = -1;
    }
out:
    if (dir_fd >= 0) {
        close(dir_fd);
    }
    return fd;
}

static bool read_regular_file(int fd, size_t minimum, size_t maximum,
                              uint8_t **data, size_t *size, Error **errp)
{
    g_autofree uint8_t *buffer = NULL;
    struct stat st;
    size_t length, done = 0;
    ssize_t count;
    uint8_t extra;

    if (fstat(fd, &st) < 0) {
        error_setg_errno(errp, errno, "Cannot stat SCUMM resource file");
        return false;
    }
    if (!S_ISREG(st.st_mode) || st.st_size < 0 ||
        (uint64_t)st.st_size < minimum || (uint64_t)st.st_size > maximum) {
        error_setg(errp, "SCUMM file must be regular and have size %zu..%zu",
                   minimum, maximum);
        return false;
    }
    length = st.st_size;
    buffer = g_malloc(length + 1);
    while (done < length) {
        count = read(fd, buffer + done, length - done);
        if (count < 0 && errno == EINTR) {
            continue;
        }
        if (count < 0) {
            error_setg_errno(errp, errno, "Cannot read SCUMM resource file");
            return false;
        }
        if (!count) {
            error_setg(errp, "SCUMM file became shorter while reading");
            return false;
        }
        done += count;
    }
    do {
        count = read(fd, &extra, 1);
    } while (count < 0 && errno == EINTR);
    if (count < 0) {
        error_setg_errno(errp, errno, "Cannot finish reading SCUMM file");
        return false;
    }
    if (count) {
        error_setg(errp, "SCUMM file became larger while reading");
        return false;
    }
    buffer[length] = 0;
    *data = g_steal_pointer(&buffer);
    *size = length;
    return true;
}

/* QEMU's JSON parser additionally accepts single-quoted strings and \\'.
 * Exclude those extensions and embedded NULs before calling its parser. */
static bool manifest_json_text(const uint8_t *data, size_t size, Error **errp)
{
    bool string = false, escaped = false;
    size_t i;

    if (memchr(data, 0, size) ||
        !g_utf8_validate((const char *)data, size, NULL)) {
        error_setg(errp, "SCUMM manifest must contain NUL-free UTF-8 JSON");
        return false;
    }
    for (i = 0; i < size; i++) {
        if (escaped) {
            if (data[i] == '\'') {
                error_setg(errp, "SCUMM manifest has a non-JSON string escape");
                return false;
            }
            escaped = false;
        } else if (string && data[i] == '\\') {
            escaped = true;
        } else if (data[i] == '"') {
            string = !string;
        } else if (!string && data[i] == '\'') {
            error_setg(errp, "SCUMM manifest requires JSON double-quoted strings");
            return false;
        }
    }
    return true;
}

static const char *get_string(const QDict *dict, const char *key, Error **errp)
{
    QString *value = qobject_to(QString, qdict_get(dict, key));
    const char *text = value ? qstring_get_str(value) : NULL;

    /* QString represents escaped U+0000 as modified UTF-8; reject it too. */
    if (!text || !g_utf8_validate(text, -1, NULL)) {
        error_setg(errp, "SCUMM manifest '%s' must be a NUL-free UTF-8 string",
                   key);
        return NULL;
    }
    return text;
}

static bool get_uint(const QDict *dict, const char *key, uint64_t minimum,
                     uint64_t maximum, uint64_t *value, Error **errp)
{
    QNum *number = qobject_to(QNum, qdict_get(dict, key));

    if (!number || !qnum_get_try_uint(number, value) ||
        *value < minimum || *value > maximum) {
        error_setg(errp, "SCUMM manifest '%s' must be an integer in "
                   "[%" PRIu64 ", %" PRIu64 "]", key, minimum, maximum);
        return false;
    }
    return true;
}

static const char *get_sha256(const QDict *dict, const char *key, Error **errp)
{
    const char *text = get_string(dict, key, errp);
    size_t i;

    if (!text) {
        return NULL;
    }
    if (strlen(text) == 64) {
        for (i = 0; i < 64; i++) {
            if (!g_ascii_isdigit(text[i]) &&
                !(text[i] >= 'a' && text[i] <= 'f')) {
                break;
            }
        }
        if (i == 64) {
            return text;
        }
    }
    error_setg(errp, "SCUMM manifest '%s' must be a lowercase SHA-256 digest",
               key);
    return NULL;
}

static bool load_resource(QDict *entry, int dir_fd, ScummRuntime *runtime,
                          ScummResourceBank *bank, size_t *total,
                          Error **errp)
{
    g_autofree uint8_t *data = NULL;
    g_autofree char *actual_sha256 = NULL;
    const char *name, *expected_sha256, *path;
    uint64_t id, declared_size;
    size_t size;
    unsigned type;
    int fd;
    bool read_ok;

    name = get_string(entry, "type", errp);
    if (!name) {
        return false;
    }
    for (type = 0; type < SCUMM_RESOURCE_TYPES; type++) {
        if (!strcmp(name, resource_names[type])) {
            break;
        }
    }
    if (type == SCUMM_RESOURCE_TYPES) {
        error_setg(errp, "SCUMM manifest has an unknown resource type");
        return false;
    }
    if (!get_uint(entry, "id", 0, SCUMM_RESOURCE_SLOTS - 1, &id, errp) ||
        !get_uint(entry, "size", SCUMM_RESOURCE_MIN, SCUMM_RESOURCE_MAX,
                  &declared_size, errp)) {
        return false;
    }
    if (id >= runtime->counts[type]) {
        error_setg(errp, "SCUMM resource %s/%" PRIu64 " exceeds its table count",
                   name, id);
        return false;
    }
    if (runtime->resources[type][id].available) {
        error_setg(errp, "SCUMM manifest repeats resource %s/%" PRIu64, name, id);
        return false;
    }
    if (declared_size > SCUMM_BANK_MAX - *total) {
        error_setg(errp, "SCUMM resource bank exceeds 64 MiB");
        return false;
    }
    expected_sha256 = get_sha256(entry, "sha256", errp);
    if (!expected_sha256) {
        return false;
    }
    path = get_string(entry, "path", errp);
    if (!path) {
        return false;
    }
    fd = open_relative_file(dir_fd, path, false, NULL, errp);
    if (fd < 0) {
        error_prepend(errp, "SCUMM resource %s/%" PRIu64 ": ", name, id);
        return false;
    }
    read_ok = read_regular_file(fd, declared_size, declared_size,
                                &data, &size, errp);
    close(fd);
    if (!read_ok) {
        error_prepend(errp, "SCUMM resource %s/%" PRIu64 ": ", name, id);
        return false;
    }
    if (((unsigned)data[0] | ((unsigned)data[1] << 8)) != size) {
        error_setg(errp, "SCUMM resource %s/%" PRIu64
                   " has a mismatched little-endian size header", name, id);
        return false;
    }
    actual_sha256 = g_compute_checksum_for_data(G_CHECKSUM_SHA256, data, size);
    if (strcmp(expected_sha256, actual_sha256)) {
        error_setg(errp, "SCUMM resource %s/%" PRIu64 " SHA-256 mismatch", name, id);
        return false;
    }
    bank->bytes[type][id] = g_steal_pointer(&data);
    g_strlcpy(bank->sha256[type][id], expected_sha256,
              sizeof(bank->sha256[type][id]));
    runtime->resources[type][id].size = size;
    runtime->resources[type][id].available = 1;
    *total += size;
    return true;
}

bool scumm_resource_bank_load(const char *manifest_path,
                             const uint8_t *code, size_t code_size,
                             ScummRuntime *runtime, ScummResourceBank **bank, bool require_object_index,
                             Error **errp)
{
    ERRP_GUARD();
    g_autofree uint8_t *manifest = NULL;
    g_autofree char *digest = NULL;
    g_autofree ScummRuntime *staged = NULL;
    ScummResourceBank *staged_bank = NULL;
    QObject *object = NULL;
    QDict *dict, *counts, *entry;
    QList *resources;
    const QListEntry *item;
    const char *text, *relative_path;
    uint64_t value;
    size_t manifest_size, total = 0;
    unsigned type;
    int root_fd = -1, dir_fd = -1, manifest_fd = -1;
    bool ok = false;

    if (!manifest_path || !*manifest_path || !runtime || !bank ||
        (!code && code_size) || code_size > SCUMM_CODE_MAX) {
        error_setg(errp, "SCUMM_RESOURCE: Invalid resource bank arguments");
        return false;
    }
    if (*bank) {
        error_setg(errp, "SCUMM_RESOURCE: Resource bank is already loaded");
        return false;
    }
    relative_path = manifest_path;
    if (manifest_path[0] == '/') {
        root_fd = open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        relative_path++;
    } else {
        root_fd = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    }
    if (root_fd < 0) {
        error_setg_errno(errp, errno, "Cannot open SCUMM manifest directory");
        goto out;
    }
    manifest_fd = open_relative_file(root_fd, relative_path, true,
                                      &dir_fd, errp);
    if (manifest_fd < 0 ||
        !read_regular_file(manifest_fd, 1, SCUMM_MANIFEST_MAX,
                           &manifest, &manifest_size, errp) ||
        !manifest_json_text(manifest, manifest_size, errp)) {
        goto out;
    }
    object = qobject_from_json((const char *)manifest, errp);
    if (!object) {
        goto out;
    }
    dict = qobject_to(QDict, object);
    if (!dict) {
        error_setg(errp, "SCUMM resource manifest must be a JSON object");
        goto out;
    }
    text = get_string(dict, "schema", errp);
    if (!text) {
        goto out;
    }
    if (strcmp(text, "fdisbull-scumm-v2-resources-1")) {
        error_setg(errp, "Unsupported SCUMM resource manifest schema");
        goto out;
    }
    text = get_string(dict, "profile", errp);
    if (!text) {
        goto out;
    }
    if (strcmp(text, "amiga-v2-isolated")) {
        error_setg(errp, "SCUMM resource manifest requires amiga-v2-isolated");
        goto out;
    }
    staged = g_new0(ScummRuntime, 1);
    staged_bank = g_new0(ScummResourceBank, 1);
    text = get_sha256(dict, "source_receipt_sha256", errp);
    if (!text) {
        goto out;
    }
    g_strlcpy(staged_bank->source_receipt_sha256, text,
              sizeof(staged_bank->source_receipt_sha256));
    if (require_object_index) {
        text = get_sha256(dict, "index_sha256", errp);
        if (!text) goto out;
        g_strlcpy(staged_bank->index_sha256, text, sizeof(staged_bank->index_sha256));
        text = get_sha256(dict, "archive_sha256", errp);
        if (!text) goto out;
        g_strlcpy(staged_bank->archive_sha256, text, sizeof(staged_bank->archive_sha256));
    }
    if (!get_uint(dict, "script_id", 1, SCUMM_RESOURCE_SLOTS - 1,
                  &value, errp)) {
        goto out;
    }
    staged->script_id = value;
    text = get_sha256(dict, "code_sha256", errp);
    if (!text) {
        goto out;
    }
    digest = g_compute_checksum_for_data(G_CHECKSUM_SHA256, code, code_size);
    if (strcmp(text, digest)) {
        error_setg(errp, "SCUMM kernel does not match manifest code_sha256");
        goto out;
    }
    g_clear_pointer(&digest, g_free);
    counts = qobject_to(QDict, qdict_get(dict, "counts"));
    resources = qobject_to(QList, qdict_get(dict, "resources"));
    if (!counts || !resources ||
        qlist_size(resources) > SCUMM_RESOURCE_TYPES * SCUMM_RESOURCE_SLOTS) {
        error_setg(errp, "SCUMM manifest requires counts and at most 1024 resources");
        goto out;
    }
    for (type = 0; type < SCUMM_RESOURCE_TYPES; type++) {
        if (!get_uint(counts, resource_names[type], 0, SCUMM_RESOURCE_SLOTS,
                      &value, errp)) {
            goto out;
        }
        staged->counts[type] = value;
    }
    QLIST_FOREACH_ENTRY(resources, item) {
        entry = qobject_to(QDict, qlist_entry_obj(item));
        if (!entry) {
            error_setg(errp, "SCUMM resource entry must be a JSON object");
            goto out;
        }
        if (!load_resource(entry, dir_fd, staged, staged_bank, &total, errp)) {
            goto out;
        }
    }
    if (!staged->resources[S_RES_SCRIPT][staged->script_id].available) {
        error_setg(errp, "SCUMM manifest omits the selected script resource");
        goto out;
    }
    if (staged->resources[S_RES_SCRIPT][staged->script_id].size - 4 != code_size ||
        (code_size && memcmp(staged_bank->bytes[S_RES_SCRIPT][staged->script_id] + 4,
                             code, code_size))) {
        error_setg(errp, "SCUMM kernel differs from selected script resource");
        goto out;
    }
    digest = g_compute_checksum_for_data(G_CHECKSUM_SHA256, manifest,
                                         manifest_size);
    g_strlcpy(staged_bank->manifest_sha256, digest,
              sizeof(staged_bank->manifest_sha256));
    staged->enabled = 1;
    scumm_runtime_reset(staged);

    /* No operation that can fail follows publication of the staged state. */
    *runtime = *staged;
    *bank = staged_bank;
    staged_bank = NULL;
    ok = true;
out:
    if (!ok) {
        error_prepend(errp, "SCUMM_RESOURCE: ");
    }
    if (manifest_fd >= 0) {
        close(manifest_fd);
    }
    if (dir_fd >= 0) {
        close(dir_fd);
    }
    if (root_fd >= 0) {
        close(root_fd);
    }
    qobject_unref(object);
    scumm_resource_bank_free(staged_bank);
    return ok;
}

/* Admit an immutable intake receipt already bound by the resource manifest. */
bool scumm_object_receipt_load(const char *path, ScummResourceBank *bank, Error **errp)
{
    ERRP_GUARD();
    g_autofree uint8_t *bytes = NULL;
    g_autofree char *digest = NULL;
    g_autofree uint8_t *owner = g_new0(uint8_t, SCUMM_OBJECT_MAX);
    g_autofree uint8_t *state = g_new0(uint8_t, SCUMM_OBJECT_MAX);
    QObject *object = NULL;
    QDict *dict, *row;
    QList *objects;
    const QListEntry *item;
    const char *relative, *text;
    uint64_t count, id, value;
    size_t size;
    unsigned index = 0;
    int root_fd = -1, fd = -1;
    bool ok = false;

    if (!path || !*path || !bank || !bank->index_sha256[0]) {
        error_setg(errp, "object receipt and manifest index identity are required");
        goto out;
    }
    relative = path;
    if (path[0] == '/') { root_fd = open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC); ++relative; }
    else root_fd = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (root_fd < 0) { error_setg_errno(errp, errno, "cannot open receipt root"); goto out; }
    fd = open_relative_file(root_fd, relative, true, NULL, errp);
    if (fd < 0 || !read_regular_file(fd, 1, 4u * 1024u * 1024u, &bytes, &size, errp) ||
        !manifest_json_text(bytes, size, errp)) goto out;
    digest = g_compute_checksum_for_data(G_CHECKSUM_SHA256, bytes, size);
    if (strcmp(digest, bank->source_receipt_sha256)) {
        error_setg(errp, "object receipt digest does not match manifest"); goto out;
    }
    object = qobject_from_json((const char *)bytes, errp);
    if (!object) goto out;
    dict = qobject_to(QDict, object);
    if (!dict) { error_setg(errp, "object receipt must be a JSON object"); goto out; }
    text = get_string(dict, "schema", errp);
    if (!text) goto out;
    if (strcmp(text, "fdisbull-scumm-v2-intake-1")) {
        error_setg(errp, "unsupported object receipt schema"); goto out;
    }
    text = get_sha256(dict, "index_sha256", errp);
    if (!text) goto out;
    if (strcmp(text, bank->index_sha256)) { error_setg(errp, "object index identity mismatch"); goto out; }
    text = get_sha256(dict, "archive_sha256", errp);
    if (!text) goto out;
    if (strcmp(text, bank->archive_sha256)) { error_setg(errp, "object archive identity mismatch"); goto out; }
    if (!get_uint(dict, "object_count", 1, SCUMM_OBJECT_MAX, &count, errp)) goto out;
    objects = qobject_to(QList, qdict_get(dict, "objects"));
    if (!objects || qlist_size(objects) != count) { error_setg(errp, "object table count mismatch"); goto out; }
    QLIST_FOREACH_ENTRY(objects, item) {
        row = qobject_to(QDict, qlist_entry_obj(item));
        if (!row || !get_uint(row, "id", 0, count - 1, &id, errp) || id != index ||
            !get_uint(row, "owner", 0, 15, &value, errp)) {
            if (!*errp) error_setg(errp, "object table IDs must be ordered and unique");
            goto out;
        }
        owner[index] = value;
        if (!get_uint(row, "state", 0, 15, &value, errp)) goto out;
        state[index++] = value;
    }
    memcpy(bank->initial_owner, owner, count);
    memcpy(bank->initial_state, state, count);
    bank->object_count = count;
    ok = true;
out:
    if (!ok) error_prepend(errp, "SCUMM_OBJECT_RECEIPT: ");
    if (fd >= 0) close(fd);
    if (root_fd >= 0) close(root_fd);
    qobject_unref(object);
    return ok;
}

/* Minimal normalized full-runtime catalog. Resource entries will acquire
 * versioned loaders separately; an empty catalog binds the root source. */
static bool load_actor_redirect_frames(const QDict *context,size_t count,const uint8_t *stand,
                                       uint8_t **out,Error **errp)
{
 if(!qdict_haskey(context,"animation_frames"))return true;
 QList *rows=qobject_to(QList,qdict_get(context,"animation_frames"));
 if(!rows || qlist_size(rows)!=count){error_setg(errp,"SCUMM_FULL: invalid actor redirect frame context");return false;}
 static const char *const fields[]={"init_frame","walk_frame","stand_frame","talk_start_frame","talk_stop_frame"};
 g_autofree uint8_t *frames=g_new0(uint8_t,count*5);const QListEntry *entry;size_t actor=0;
 QLIST_FOREACH_ENTRY(rows,entry){
  QDict *row=qobject_to(QDict,qlist_entry_obj(entry));uint64_t id,value;
  if(!row){error_setg(errp,"SCUMM_FULL: invalid actor redirect frame row");return false;}
  if(!get_uint(row,"id",0,255,&id,errp))return false;
  if(id!=actor){error_setg(errp,"SCUMM_FULL: redirect frame IDs must be ordered");return false;}
  for(unsigned n=0;n<5;n++){if(!get_uint(row,fields[n],0,255,&value,errp))return false;frames[actor*5+n]=value;}
  if(stand && stand[actor]!=frames[actor*5+2]){error_setg(errp,"SCUMM_FULL: conflicting stand frame contexts");return false;}
  actor++;
 }
 *out=g_steal_pointer(&frames);return true;
}

static bool load_full_resource(const char *path,uint32_t size,uint8_t **bytes,void *opaque,Error **errp)
{
 int parent=*(int *)opaque;int fd=open_relative_file(parent,path,false,NULL,errp);size_t actual=0;
 if(fd<0)return false;
 bool ok=read_regular_file(fd,size,size,bytes,&actual,errp);close(fd);return ok;
}
static bool verify_full_resource(const uint8_t *bytes,uint32_t size,const char *sha,void *opaque)
{
 g_autofree char *actual=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 return actual && !strcmp(actual,sha);
}
static bool verify_costume_resource(const uint8_t *bytes,size_t size,const char *sha)
{
 g_autofree char *actual=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,size);
 return actual && !strcmp(actual,sha);
}
static bool verify_geometry_resource(const uint8_t *bytes,size_t size,const char *sha,void *opaque)
{
 return verify_costume_resource(bytes,size,sha);
}

bool scumm_full_catalog_load(const char *path,const uint8_t *code,size_t code_size,
                             unsigned version,unsigned *dialect,ScummFullState *full,
                             char catalog_sha256[65],Error **errp)
{
 ERRP_GUARD();
 g_autofree uint8_t *data=NULL;g_autofree char *digest=NULL;QObject *object=NULL;
 QDict *dict;QList *resources;const char *text,*relative=path;uint64_t number;
 int root=-1,parent=-1,fd=-1;size_t size;bool ok=false;int64_t key;
 g_autofree ObjectLogicEntry *entries=NULL;g_autofree uint8_t *owner=NULL,*state=NULL,*initial_owner=NULL,*initial_state=NULL,*seen=NULL;
 uint32_t object_count=0,resource_count=0;bool scheduler_enabled=false;uint16_t root_script_id=0;
 ActorElevationContext *elevation=NULL;RoomOwnedContext *room_owned=NULL;VerbDeclaration *verb=NULL;V0BitsDeclaration *bits_decl=NULL;V0BitsContext *bits=NULL;
 ScummFullResource *staged_resources=NULL;FullResourceAdmission *admission=NULL;ActorCostumeContext *costume=NULL;ActorGeometryContext *geometry=NULL;ActorPresentationContext *presentation=NULL;ActorShowScaleContext *show_scale=NULL;ActorV0Context *v0=NULL;ObjectContextRuntime *object_context=NULL;AudioCatalogContext *audio=NULL;ScummCameraContext *camera=NULL;ScummUIContext *ui=NULL;TextPrintContext *text_context=NULL;DialogDeclaration *dialog=NULL;bool actor_loaded=false;
 if(!path||!*path||!code||!code_size||!dialect||!full){
  error_setg(errp,"SCUMM_FULL: invalid catalog arguments");return false;
 }
 if(path[0]=='/'){root=open("/",O_RDONLY|O_DIRECTORY|O_CLOEXEC);relative++;}
 else root=open(".",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
 if(root<0){error_setg_errno(errp,errno,"SCUMM_FULL: cannot open catalog root");goto out;}
 fd=open_relative_file(root,relative,true,&parent,errp);
 if(fd<0||!read_regular_file(fd,1,SCUMM_MANIFEST_MAX,&data,&size,errp)||!manifest_json_text(data,size,errp))goto out;
 object=qobject_from_json((const char *)data,errp);if(!object)goto out;
 dict=qobject_to(QDict,object);if(!dict){error_setg(errp,"SCUMM_FULL: catalog must be an object");goto out;}
 text=get_string(dict,"schema",errp);if(!text)goto out;
 if(strcmp(text,"fdisbull-scumm-full-catalog-1")){error_setg(errp,"SCUMM_FULL: unsupported catalog schema");goto out;}
 if(!get_uint(dict,"version",0,2,&number,errp))goto out;
 if(number!=version){error_setg(errp,"SCUMM_FULL: catalog version mismatch");goto out;}
 text=get_string(dict,"dialect",errp);if(!text)goto out;
 unsigned selected;
 if(!strcmp(text,"classic"))selected=SCUMM_DIALECT_CLASSIC;
 else if(!strcmp(text,"nes"))selected=SCUMM_DIALECT_NES;
 else if(!strcmp(text,"c64"))selected=SCUMM_DIALECT_C64;
 else{error_setg(errp,"SCUMM_FULL: unknown dialect");goto out;}
 if(!get_uint(dict,"code_size",1,SCUMM_CODE_MAX,&number,errp))goto out;
 if(number!=code_size){error_setg(errp,"SCUMM_FULL: code size mismatch");goto out;}
 text=get_sha256(dict,"code_sha256",errp);if(!text)goto out;
 digest=g_compute_checksum_for_data(G_CHECKSUM_SHA256,code,code_size);
 if(strcmp(text,digest)){error_setg(errp,"SCUMM_FULL: code digest mismatch");goto out;}
 g_clear_pointer(&digest,g_free);
 if(!get_uint(dict,"variable_count",1,65536,&number,errp))goto out;
 uint32_t variables=number;QNum *key_number=qobject_to(QNum,qdict_get(dict,"cutscene_exit_key"));
 if(!key_number || !qnum_get_try_int(key_number,&key) || key < -1 || key == 255 || key >= variables){
  error_setg(errp,"SCUMM_FULL: invalid cutscene_exit_key");goto out;
 }
 text=get_string(dict,"game_hooks",errp);if(!text)goto out;
 if(strcmp(text,"none")){error_setg(errp,"SCUMM_FULL: unsupported game hooks");goto out;}
 resources=qobject_to(QList,qdict_get(dict,"resources"));
 if(!resources || qlist_size(resources)>1024){error_setg(errp,"SCUMM_FULL: invalid resource list");goto out;}
 if(qdict_haskey(dict,"scheduler")){
  text=get_string(dict,"scheduler",errp);if(!text)goto out;
  if(strcmp(text,"v2-global-pass") || version!=2){error_setg(errp,"SCUMM_FULL: unsupported scheduler profile");goto out;}
  if(!get_uint(dict,"root_script_id",1,65535,&number,errp))goto out;
  scheduler_enabled=true;root_script_id=number;
 }else if(qdict_haskey(dict,"root_script_id")){
  error_setg(errp,"SCUMM_FULL: root_script_id requires a scheduler");goto out;
 }
 resource_count=qlist_size(resources);
 if(resource_count && !scheduler_enabled){error_setg(errp,"SCUMM_FULL: script resources require v2-global-pass");goto out;}
 if(resource_count){
  size_t total=0;staged_resources=g_new0(ScummFullResource,resource_count);const QListEntry *item;unsigned pos=0;
  QLIST_FOREACH_ENTRY(resources,item){
   QDict *row=qobject_to(QDict,qlist_entry_obj(item));uint64_t id,declared;
   if(!row){error_setg(errp,"SCUMM_FULL: resource row must be an object");goto out;}
   text=get_string(row,"type",errp);if(!text)goto out;
   if(strcmp(text,"script")){error_setg(errp,"SCUMM_FULL: unsupported resource type");goto out;}
   if(!get_uint(row,"id",1,65535,&id,errp)||!get_uint(row,"size",1,SCUMM_CODE_MAX,&declared,errp))goto out;
   if(id==root_script_id){error_setg(errp,"SCUMM_FULL: root script ID is already bound");goto out;}
   for(unsigned prior=0;prior<pos;prior++)if(staged_resources[prior].source.id==id){error_setg(errp,"SCUMM_FULL: duplicate script ID");goto out;}
   if(declared>SCUMM_BANK_MAX-total){error_setg(errp,"SCUMM_FULL: resource bank exceeds limit");goto out;}
   const char *expected=get_sha256(row,"sha256",errp);if(!expected)goto out;
   const char *relative_file=get_string(row,"path",errp);if(!relative_file)goto out;
   int resource_fd=open_relative_file(parent,relative_file,false,NULL,errp);if(resource_fd<0)goto out;
   uint8_t *bytes=NULL;size_t actual=0;bool loaded=read_regular_file(resource_fd,declared,declared,&bytes,&actual,errp);close(resource_fd);
   if(!loaded)goto out;
   g_autofree char *resource_hash=g_compute_checksum_for_data(G_CHECKSUM_SHA256,bytes,actual);
   if(strcmp(expected,resource_hash)){g_free(bytes);error_setg(errp,"SCUMM_FULL: script digest mismatch");goto out;}
   ScummFullResource *resource=&staged_resources[pos++];resource->staged_bytes=bytes;
   resource->source=(ScummViewResource){.bytes=bytes,.size=actual,.id=id,.kind=S_RES_SCRIPT,.version=version,.dialect=selected};resource->resource_alias_index=-1;
   g_strlcpy(resource->source.sha256,resource_hash,sizeof(resource->source.sha256));total+=actual;
  }
 }
 bool has_count=qdict_haskey(dict,"object_table_count"),has_objects=qdict_haskey(dict,"objects");
 if(has_count!=has_objects){error_setg(errp,"SCUMM_FULL: object table count and rows must appear together");goto out;}
 if(has_count){
  if(!get_uint(dict,"object_table_count",0,version==0?256:65536,&number,errp))goto out;
  object_count=number;QList *objects=qobject_to(QList,qdict_get(dict,"objects"));
  if(!objects || qlist_size(objects)!=object_count){error_setg(errp,"SCUMM_FULL: object rows must cover the table exactly");goto out;}
  if(object_count){
   QBool *protection=qobject_to(QBool,qdict_get(dict,"copy_protection"));
   if(!protection || !qbool_get_bool(protection)){error_setg(errp,"SCUMM_FULL: explicit copy protection is required for object state");goto out;}
   entries=g_new0(ObjectLogicEntry,object_count);owner=g_new0(uint8_t,object_count);state=g_new0(uint8_t,object_count);
   initial_owner=g_new0(uint8_t,object_count);initial_state=g_new0(uint8_t,object_count);seen=g_new0(uint8_t,object_count);
   const QListEntry *item;
   QLIST_FOREACH_ENTRY(objects,item){
    QDict *row=qobject_to(QDict,qlist_entry_obj(item));uint64_t id,index,own,st;
    if(!row){error_setg(errp,"SCUMM_FULL: object row must be an object");goto out;}
    text=get_string(row,"kind",errp);if(!text)goto out;
    if(strcmp(text,"foreground")){error_setg(errp,"SCUMM_FULL: object kind is not supported");goto out;}
    if(!get_uint(row,"id",0,65535,&id,errp)||!get_uint(row,"table_index",0,65535,&index,errp)||
       !get_uint(row,"owner",0,255,&own,errp)||!get_uint(row,"state",0,255,&st,errp))goto out;
    if(id!=index || index>=object_count || seen[index]){error_setg(errp,"SCUMM_FULL: invalid or duplicate object row");goto out;}
    seen[index]=1;entries[index]=(ObjectLogicEntry){id,index,OBJECT_LOGIC_FOREGROUND,true};
    owner[index]=initial_owner[index]=own;state[index]=initial_state[index]=st;
   }
  }
 }
 int32_t actor_ego_var=-1;
 if(qdict_haskey(dict,"actor_context")){
  QDict *context=qobject_to(QDict,qdict_get(dict,"actor_context"));
  if(context && qdict_haskey(context,"ego_var")){
   if(!get_uint(context,"ego_var",0,variables-1,&number,errp))goto out;
   QBool *known=qobject_to(QBool,qdict_get(context,"ego_known"));
   if(!known || !qbool_get_bool(known)){error_setg(errp,"SCUMM_FULL: ego_var requires known initial ego");goto out;}
   actor_ego_var=number;
  }
 }
 digest=g_compute_checksum_for_data(G_CHECKSUM_SHA256,data,size);
 if(qdict_haskey(dict,"bitvars_context")){
  QDict *ctx=qobject_to(QDict,qdict_get(dict,"bitvars_context"));
  if(!v0_bits_catalog_parse(ctx,version,selected,&bits_decl,errp))goto out;
  bits=g_new0(V0BitsContext,1);if(!v0_bits_init(bits,bits_decl->initial,digest,1)){error_setg(errp,"SCUMM_FULL: bitvars initialization failed");goto out;}
 }
 if(qdict_haskey(dict,"resource_context") &&
    !full_resource_catalog_admit(dict,version,selected,digest,1,scheduler_enabled,root_script_id,
      code,code_size,staged_resources,resource_count,load_full_resource,verify_full_resource,&parent,&admission,errp))goto out;
 if(!scumm_actor_catalog_load(dict,version,selected,digest,&full->actor,&full->actor_enabled,&full->actor_palette,&full->initial_actor_palette,&full->actor_palette_count,&full->actor_names,&full->actor_stand_frames,&full->actor_walk_scripts,errp))goto out;
 actor_loaded=true;
 if(qdict_haskey(dict,"verb_context")){
  QDict *ctx=qobject_to(QDict,qdict_get(dict,"verb_context"));
  if(selected!=SCUMM_DIALECT_CLASSIC){error_setg(errp,"SCUMM_FULL: unsupported verb context profile");goto out;}
  if(!verb_catalog_parse(ctx,version,&verb,errp))goto out;
  if(full->actor_enabled && (((full->actor.game==FULL_ACTOR_MANIAC)!=(verb->profile.game==VERB_GAME_MANIAC)) ||
     (version==2 && verb->profile.game==VERB_GAME_MANIAC && full->actor.maniac_v2_demo!=verb->profile.demo))){
   error_setg(errp,"SCUMM_FULL: verb and actor profiles conflict");goto out;
  }
 }
 if(qdict_haskey(dict,"room_context")){
  QDict *ctx=qobject_to(QDict,qdict_get(dict,"room_context"));
  if(!full->actor_enabled || !ctx){error_setg(errp,"SCUMM_FULL: room context requires bound actor profile");goto out;}
  if(!room_owned_catalog_admit(ctx,&full->actor,digest,1,&room_owned,errp))goto out;
 }
 if(qdict_haskey(dict,"actor_context")){
  QDict *ctx=qobject_to(QDict,qdict_get(dict,"actor_context"));
  if(ctx && qdict_haskey(ctx,"elevation")){
   if(!full->actor_enabled){error_setg(errp,"SCUMM_FULL: elevation requires bound actor profile");goto out;}
   if(!actor_elevation_catalog_admit(ctx,&full->actor,digest,1,&elevation,errp))goto out;
  }
 }
 if(full->actor_enabled && admission &&
    ((full->actor.game==FULL_ACTOR_MANIAC)!=admission->game_is_maniac)){
  error_setg(errp,"SCUMM_FULL: actor and resource game bindings conflict");goto out;
 }
 if(full->actor_enabled && !load_actor_redirect_frames(qobject_to(QDict,qdict_get(dict,"actor_context")),full->actor.state.actor_count,full->actor_stand_frames,&full->actor_redirect_frames,errp))goto out;
 if(qdict_haskey(dict,"actor_context")){
  QDict *actor_context=qobject_to(QDict,qdict_get(dict,"actor_context"));
  if(actor_context && qdict_haskey(actor_context,"geometry")){
   if(!admission){error_setg(errp,"SCUMM_FULL: geometry requires resource context");goto out;}
   if(!actor_geometry_catalog_admit(actor_context,&full->actor,&admission->runtime,verify_geometry_resource,NULL,&geometry,errp))goto out;
  }
  if(actor_context && (qdict_haskey(actor_context,"costume_state") || qdict_haskey(actor_context,"old_bundle_no_new_costumes"))){
   if(!admission){error_setg(errp,"SCUMM_FULL: costume state requires resource context");goto out;}
   if(!actor_costume_catalog_admit(actor_context,&full->actor,full->actor_palette,full->actor_palette_count,&costume,errp))goto out;
  }
  if(actor_context && qdict_haskey(actor_context,"v0_state")){
   if(!actor_v0_catalog_admit(actor_context,&full->actor,&v0,errp))goto out;
  }
  if(actor_context && qdict_haskey(actor_context,"show_scale")){
   if(!costume){error_setg(errp,"SCUMM_FULL: show scale requires costume state");goto out;}
   if(!actor_show_scale_catalog_admit(actor_context,costume,&show_scale,errp))goto out;
  }
  if(actor_context && qdict_haskey(actor_context,"costume_presentation")){
   if(!costume){error_setg(errp,"SCUMM_FULL: presentation requires costume state");goto out;}
   if(!actor_presentation_catalog_admit(actor_context,costume,&presentation,errp))goto out;
  }
 }
 if(qdict_haskey(dict,"camera_context")){
  QDict *context=qobject_to(QDict,qdict_get(dict,"camera_context"));
  if(!context || !scumm_camera_catalog_admit(context,version,selected,0,variables,digest,&camera,errp))goto out;
 }
 if(qdict_haskey(dict,"ui_context")){
  QDict *context=qobject_to(QDict,qdict_get(dict,"ui_context"));
  if(!context || !camera){error_setg(errp,"SCUMM_FULL: UI context requires camera context");goto out;}
  if(!scumm_ui_catalog_admit(context,version,selected,0,camera,digest,&ui,errp))goto out;
 }
 if(qdict_haskey(dict,"text_context")){
  QDict *context=qobject_to(QDict,qdict_get(dict,"text_context"));
  if(!context || !text_catalog_admit(context,version,selected,0,digest,&text_context,errp))goto out;
 }
 if(text_context && camera && text_context->screen_width!=camera->profile.screen_width){error_setg(errp,"SCUMM_FULL: text and camera screen widths conflict");goto out;}
 if(qdict_haskey(dict,"audio_context")){
  QDict *context=qobject_to(QDict,qdict_get(dict,"audio_context"));
  if(!context || !admission){error_setg(errp,"SCUMM_FULL: audio context requires resource context");goto out;}
  if(!audio_catalog_admit(context,version,selected,admission->runtime.reset_epoch,variables,true,digest,&admission->runtime,&audio,errp))goto out;
 }
 if(qdict_haskey(dict,"dialog_context")){
  QDict *context=qobject_to(QDict,qdict_get(dict,"dialog_context"));
  if(!context || !audio || !text_context){error_setg(errp,"SCUMM_FULL: dialog context requires audio and text contexts");goto out;}
  if(!dialog_catalog_parse(context,version,selected,0,digest,&dialog,errp))goto out;
  if(room_owned&&((room_owned->profile==ROOM_PROFILE_CLASSIC_DOS_SMALL_HEADER_NON_HE_MANIAC_ZAK&&dialog->profile.platform_profile!=1)||(room_owned->profile==ROOM_PROFILE_CLASSIC_AMIGA_V2_SMALL_HEADER_NON_HE_MANIAC&&dialog->profile.platform_profile!=2))){error_setg(errp,"SCUMM_FULL: room and dialog platform profiles conflict");goto out;}
  if(dialog->profile.screen_width!=text_context->screen_width){error_setg(errp,"SCUMM_FULL: text and dialog screen widths conflict");goto out;}
  if(dialog->profile.screen_width%8||dialog->profile.strip_count!=dialog->profile.screen_width/8){error_setg(errp,"SCUMM_FULL: dialog strip count conflicts with screen width");goto out;}
 }
 if(qdict_haskey(dict,"object_context")){
  QDict *context=qobject_to(QDict,qdict_get(dict,"object_context"));
  if(!context || !admission){error_setg(errp,"SCUMM_FULL: object context requires resource context");goto out;}
  if(!object_context_catalog_admit(context,&admission->runtime,object_count,verify_full_resource,NULL,&object_context,errp))goto out;
 }
 full->costume_context=costume;if(costume)full->costume_verify=verify_costume_resource;costume=NULL;
 full->presentation_context=presentation;presentation=NULL;
 full->show_scale_context=show_scale;show_scale=NULL;
 full->v0_context=v0;if(v0)full->costume_verify=verify_costume_resource;v0=NULL;
 full->object_context=object_context;object_context=NULL;
 full->audio_context=audio;audio=NULL;
 full->camera_context=camera;camera=NULL;
 full->ui_context=ui;ui=NULL;
 full->text_context=text_context;text_context=NULL;
 full->dialog_declaration=dialog;dialog=NULL;
 full->verb_declaration=verb;verb=NULL;
 full->v0_bits_context=bits;bits=NULL;
 full->elevation_context=elevation;elevation=NULL;
 full->room_owned_context=room_owned;room_owned=NULL;
 full->geometry_context=geometry;
 if(geometry){full->geometry_verify=verify_geometry_resource;full->actor.state.room_generation=geometry->room_generation;
  full->actor.state.box_count=geometry->box_count;g_strlcpy(full->actor.state.room_sha256,geometry->resource_sha256,65);}
 geometry=NULL;
 g_strlcpy(catalog_sha256,digest,65);*dialect=selected;
 full->variable_count=variables;full->cutscene_exit_key=key;full->actor_ego_var=actor_ego_var;
 full->object_catalog=(ObjectLogicCatalog){g_steal_pointer(&entries),object_count};
 full->object_tables=(ObjectLogicTables){g_steal_pointer(&owner),g_steal_pointer(&state),object_count};
 full->object_table_known=has_count;
 full->initial_owner=g_steal_pointer(&initial_owner);full->initial_state=g_steal_pointer(&initial_state);
 full->root_resource_alias_index=-1;
 if(admission){
  full->resource_admission=admission;full->resource_runtime=admission->runtime;
  full->resource_entries=admission->entries;full->resource_initial=admission->initial;
  full->resource_shadow=g_new0(FullResourceEntry,MAX(admission->row_count,1));
  full->resource_shadow_initial=g_new0(FullResourceEntry,MAX(admission->row_count,1));
  full->resource_epoch=admission->runtime.reset_epoch;full->resource_game_maniac=admission->game_is_maniac;
  full->resource_context_enabled=true;full->intrinsic_verify=verify_full_resource;full->root_resource_alias_index=admission->root_alias;
  for(uint32_t n=0;n<resource_count;n++){
   staged_resources[n].resource_alias_index=admission->global_aliases[n];
   if(staged_resources[n].resource_alias_index>=0)
    staged_resources[n].resident=admission->entries[staged_resources[n].resource_alias_index].resident;
  }
  admission=NULL;
 }
 full->scheduler_enabled=scheduler_enabled;full->root_script_id=root_script_id;
 full->resources=staged_resources;full->resource_count=resource_count;staged_resources=NULL;ok=true;
out:
 v0_bits_catalog_free(bits_decl);g_free(bits);
 verb_catalog_free(verb);
 room_owned_catalog_free(room_owned);
 actor_elevation_catalog_free(elevation);
 actor_costume_catalog_free(costume);actor_presentation_catalog_free(presentation);actor_show_scale_catalog_free(show_scale);actor_v0_catalog_free(v0);object_context_free(object_context);audio_catalog_free(audio);scumm_camera_catalog_free(camera);scumm_ui_catalog_free(ui);text_catalog_free(text_context);dialog_declaration_free(dialog);g_free(geometry);
 if(!ok && actor_loaded){
  g_clear_pointer(&full->actor_stand_frames,g_free);g_clear_pointer(&full->actor_redirect_frames,g_free);g_clear_pointer(&full->actor_walk_scripts,g_free);
  g_clear_pointer(&full->actor_names,g_free);g_clear_pointer(&full->actor_palette,g_free);
  g_clear_pointer(&full->initial_actor_palette,g_free);g_clear_pointer(&full->actor.state.actors,g_free);
  g_clear_pointer(&full->actor.initial,g_free);full->actor_enabled=false;
 }
 full_resource_catalog_free(admission);
 if(staged_resources){for(unsigned i=0;i<resource_count;i++)g_free(staged_resources[i].staged_bytes);g_free(staged_resources);}
 if(object)qobject_unref(object);
 if(fd>=0)close(fd);if(parent>=0)close(parent);if(root>=0)close(root);
 return ok;
}

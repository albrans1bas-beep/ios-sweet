#!/usr/bin/env python3
"""IDL stub generator — S2 mixed-mode, PLAN-V2 / docs/MIXED-MODE.md.

    python tools/sweet-idl.py tools/sweet-idl-sample.idl -o /tmp/stubs.c
    python tools/sweet-idl.py libm.idl --list
    python tools/sweet-idl.py libm.idl --check

Takes a small IDL file describing leaf-library functions (libm, zlib,
CommonCrypto one-shot calls first) and generates the C marshalling
stubs our QEMU fork calls instead of translating the guest function
body. One stub per function: translate guest pointers through the
guest-memory mapping, call the host's native function, marshal the
result back, and save/restore the guest errno and FP environment
around the host call (docs/MIXED-MODE.md: a host libm changing the
FP flags must not leak into the guest).

IDL syntax (one declaration per line, `#` comments):

    lib libm header <math.h>
    lib zlib header <zlib.h> link -lz
    lib commoncrypto header <CommonCrypto/CommonDigest.h> guard SWEET_HAVE_COMMONCRYPTO
    func double sin(double x)
    func int compress(buf[out,dest_len] dest, out_scalar<uLong> dest_len,
                      buf[in,src_len] src, uLong src_len)
    func ptr CC_SHA256(buf[in,len] data, uint32_t len, buf[out,32] md)

Argument kinds:

    <scalar> name            scalar passed by value (same width both sides)
    ptr name                 opaque guest pointer, translated with
                             sweet_guest_to_host() at the call site
    buf[in,len] name         guest buffer, read-only; len is a scalar
                             argument of this function or a literal
    buf[out,len] name        guest buffer the callee writes; len is the
                             capacity (a scalar argument or a literal)
    buf[inout,len] name      both directions
    in_scalar<T> name        pointer to a guest scalar, read before the call
    out_scalar<T> name       pointer to a guest scalar, read before the
                             call and written back after it (e.g. zlib's
                             uLongf *destLen: capacity in, used length out)

Deliberate refusals, from docs/MIXED-MODE.md:

* function-pointer arguments are rejected — a callback means the host
  library calls back into translated guest code, which needs a guest
  trampoline (SQLite is the same story; do it after 1-3 are proven).
* struct-by-value arguments are rejected — arm64 and x86-64 pass them
  differently, and the generator does not do the conversion yet.
* unknown types are rejected rather than guessed at, because a wrong
  size or alignment in one stub corrupts the guest stack.

The generated file includes "sweet-stub.h", which the fork provides:
SweetMem, guest_ptr_t, sweet_guest_to_host(), sweet_guest_check_range(),
sweet_guest_read()/sweet_guest_write(), sweet_errno_save()/restore(),
sweet_fenv_save()/restore(), and the SweetStubEntry registry type.

Exit codes: 0 generated (or --list/--check passed), 1 usage/IO error,
2 IDL error.
"""

import argparse
import os
import re
import sys

SCALARS = {
    "double", "float", "int", "long", "size_t",
    "uLong", "uLongf", "uInt", "uint32_t", "uint64_t",
    "int32_t", "int64_t", "unsigned int", "unsigned long",
    "unsigned char", "char",
}

# Scalar types that can be a buffer length.
INT_SCALARS = {
    "int", "long", "size_t", "uLong", "uLongf", "uInt",
    "uint32_t", "uint64_t", "int32_t", "int64_t",
    "unsigned int", "unsigned long",
}

IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
LIB_RE = re.compile(
    r"^lib\s+(?P<name>[A-Za-z0-9_.-]+)"
    r"(?:\s+header\s+(?P<header><[^>]+>|\"[^\"]+\"))?"
    r"(?:\s+link\s+(?P<link>\S+))?"
    r"(?:\s+guard\s+(?P<guard>[A-Za-z_][A-Za-z0-9_]*))?\s*$")
FUNC_RE = re.compile(
    r"^func\s+(?P<ret>\S+(?:\s+\S+)?)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*"
    r"\((?P<args>.*)\)\s*$")
BUF_RE = re.compile(
    r"^buf\[(?P<dir>in|out|inout),(?P<len>[A-Za-z_][A-Za-z0-9_]*|\d+)\]$")
SCALAR_PTR_RE = re.compile(
    r"^(?P<kind>in_scalar|out_scalar)<(?P<type>[^>]+)>$")


class IDLError(Exception):
    pass


class Arg:
    def __init__(self, kind, ctype, name, length=None):
        self.kind = kind          # scalar | ptr | buf | in_scalar | out_scalar
        self.ctype = ctype        # host C type (scalars, ptr targets)
        self.name = name
        self.length = length      # buf extent: arg name or literal int
        self.direction = None     # buf only: in | out | inout

    def __repr__(self):
        return "Arg(%s %s %s)" % (self.kind, self.ctype, self.name)


class Func:
    def __init__(self, ret, name, args, lib):
        self.ret = ret
        self.name = name
        self.args = args
        self.lib = lib


class Lib:
    def __init__(self, name, header=None, link=None, guard=None):
        self.name = name
        self.header = header
        self.link = link
        self.guard = guard
        self.funcs = []


def parse_arg(text, lineno):
    text = text.strip()
    if not text:
        raise IDLError("line %d: empty argument" % lineno)
    if "*" in text or "(" in text:
        raise IDLError(
            "line %d: %r — function pointers and raw pointers are not "
            "supported; a callback needs a guest trampoline, use ptr or "
            "buf[...] instead" % (lineno, text))
    m = BUF_RE.match(text.rsplit(None, 1)[0]) if " " in text else None
    if m and " " in text:
        head, name = text.rsplit(None, 1)
        m = BUF_RE.match(head)
        if not m:
            raise IDLError("line %d: bad buf argument %r" % (lineno, text))
        if not IDENT.match(name):
            raise IDLError("line %d: bad argument name %r" % (lineno, name))
        arg = Arg("buf", "uint8_t *", name, length=m.group("len"))
        arg.direction = m.group("dir")
        return arg
    m = SCALAR_PTR_RE.match(text.rsplit(None, 1)[0]) if " " in text else None
    if m and " " in text:
        head, name = text.rsplit(None, 1)
        m = SCALAR_PTR_RE.match(head)
        if not m:
            raise IDLError("line %d: bad scalar-pointer argument %r"
                           % (lineno, text))
        ctype = m.group("type").strip()
        if ctype not in SCALARS:
            raise IDLError(
                "line %d: unknown scalar type %r in %r" % (lineno, ctype, text))
        if not IDENT.match(name):
            raise IDLError("line %d: bad argument name %r" % (lineno, name))
        return Arg(m.group("kind"), ctype, name)
    # Plain "<type> <name>"; the type may contain a space (unsigned int).
    m = re.match(r"^(?P<type>.+?)\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)$", text)
    if not m:
        raise IDLError("line %d: cannot parse argument %r" % (lineno, text))
    ctype, name = m.group("type").strip(), m.group("name")
    if ctype == "ptr":
        return Arg("ptr", "guest_ptr_t", name)
    if ctype.startswith("struct ") or ctype.startswith("union "):
        raise IDLError(
            "line %d: struct-by-value argument %r is not supported — arm64 "
            "and x86-64 pass structs differently and the generator does not "
            "convert them yet" % (lineno, text))
    if ctype not in SCALARS:
        raise IDLError(
            "line %d: unknown type %r in argument %r — add it to the scalar "
            "set or describe the argument as ptr / buf[...]" % (lineno, ctype, text))
    return Arg("scalar", ctype, name)


def parse_idl(path):
    libs, funcs, seen = [], {}, set()
    cur = None
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    for lineno, raw in enumerate(lines, 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        m = LIB_RE.match(line)
        if m:
            cur = Lib(m.group("name"), m.group("header"),
                      m.group("link"), m.group("guard"))
            libs.append(cur)
            continue
        m = FUNC_RE.match(line)
        if m:
            if cur is None:
                raise IDLError(
                    "line %d: func %r before any lib block"
                    % (lineno, m.group("name")))
            ret = m.group("ret").strip()
            name = m.group("name")
            if ret not in SCALARS and ret not in ("void", "ptr"):
                if ret.startswith("struct ") or ret.startswith("union "):
                    raise IDLError(
                        "line %d: struct-by-value return %r is not supported"
                        % (lineno, ret))
                raise IDLError("line %d: unknown return type %r"
                               % (lineno, ret))
            if name in seen:
                raise IDLError("line %d: duplicate function %r"
                               % (lineno, name))
            seen.add(name)
            argtext = m.group("args").strip()
            args = []
            if argtext and argtext != "void":
                depth = 0
                parts, buf = [], ""
                for ch in argtext:
                    if ch in "<[":
                        depth += 1
                    elif ch in ">]":
                        depth -= 1
                    if ch == "," and depth == 0:
                        parts.append(buf)
                        buf = ""
                    else:
                        buf += ch
                parts.append(buf)
                args = [parse_arg(p, lineno) for p in parts]
            # A buf's length must be a scalar integer arg or a literal.
            by_name = {a.name: a for a in args}
            for a in args:
                if a.kind != "buf":
                    continue
                ln = a.length
                if ln.isdigit():
                    if int(ln) < 0:
                        raise IDLError(
                            "line %d: negative buf length in %r"
                            % (lineno, a.name))
                    continue
                target = by_name.get(ln)
                if target is None:
                    raise IDLError(
                        "line %d: buf %r names length %r, which is not an "
                        "argument of %s" % (lineno, a.name, ln, name))
                if target.kind == "scalar":
                    if target.ctype not in INT_SCALARS:
                        raise IDLError(
                            "line %d: buf %r length %r must be an integer "
                            "scalar argument, not %s"
                            % (lineno, a.name, ln, target.ctype))
                elif target.kind in ("in_scalar", "out_scalar"):
                    if target.ctype not in INT_SCALARS:
                        raise IDLError(
                            "line %d: buf %r length %r must be an integer "
                            "scalar argument, not %s"
                            % (lineno, a.name, ln, target.ctype))
                else:
                    raise IDLError(
                        "line %d: buf %r length %r must be an integer scalar "
                        "argument, not %s" % (lineno, a.name, ln, target.kind))
            func = Func(ret, name, args, cur)
            cur.funcs.append(func)
            funcs[name] = func
            continue
        raise IDLError("line %d: cannot parse %r" % (lineno, raw.strip()))
    if not funcs:
        raise IDLError("no functions described in %s" % path)
    return libs, funcs


def zero_value(ret):
    if ret == "void":
        return None
    if ret in ("double", "float"):
        return "0.0"
    if ret == "ptr":
        return "0"
    return "0"


def host_arg_expr(arg):
    if arg.kind == "scalar":
        return arg.name
    if arg.kind == "ptr":
        return "sweet_guest_to_host(mem, %s)" % arg.name
    if arg.kind == "buf":
        return "h_%s" % arg.name
    if arg.kind in ("in_scalar", "out_scalar"):
        return "&h_%s" % arg.name
    raise AssertionError(arg.kind)


def host_arg_decl(arg):
    if arg.kind == "scalar":
        return "%s %s" % (arg.ctype, arg.name)
    # Pointers arrive as guest addresses; the stub translates them.
    return "guest_ptr_t %s" % arg.name


def gen_stub(func):
    ret = "guest_ptr_t" if func.ret == "ptr" else func.ret
    lines = []
    lines.append("/* %s: %s %s(%s) */" % (
        func.lib.name, func.ret, func.name,
        ", ".join("%s %s" % (a.ctype if a.kind == "scalar" else a.kind, a.name)
                  for a in func.args)))
    decls = ", ".join(host_arg_decl(a) for a in func.args)
    lines.append("%s sweet_stub_%s(SweetMem *mem%s%s)" % (
        ret, func.name, ", " if decls else "", decls))
    lines.append("{")
    lines.append("    (void)mem;")
    for a in func.args:
        if a.kind == "buf":
            const = "const " if a.direction == "in" else ""
            lines.append("    %suint8_t *h_%s = sweet_guest_to_host(mem, %s);"
                         % (const, a.name, a.name))
        elif a.kind in ("in_scalar", "out_scalar"):
            lines.append("    %s h_%s;" % (a.ctype, a.name))
    if func.ret not in ("void", "ptr"):
        lines.append("    %s ret;" % ret)
    lines.append("    int saved_errno;")
    lines.append("    sweet_fenv_t saved_fenv;")
    lines.append("")
    # Translate pointer-to-scalar arguments before the call.
    for a in func.args:
        if a.kind in ("in_scalar", "out_scalar"):
            lines.append("    sweet_guest_read(mem, %s, &h_%s, sizeof h_%s);"
                         % (a.name, a.name, a.name))
    # The fork checks the guest range is mapped; a bad range fails the
    # stub instead of letting the host call touch unmapped memory.
    for a in func.args:
        if a.kind == "buf":
            length = a.length
            if not length.isdigit():
                length = "h_%s" % length if any(
                    x.name == a.length and x.kind == "out_scalar"
                    for x in func.args) else length
            zero = zero_value(func.ret)
            lines.append(
                "    if (!sweet_guest_check_range(mem, %s, (size_t)%s))"
                % (a.name, length))
            if func.ret == "void":
                lines.append("        return;")
            else:
                lines.append("        return %s;" % zero)
    lines.append("    saved_errno = sweet_errno_save();")
    lines.append("    sweet_fenv_save(&saved_fenv);")
    call = "%s(%s)" % (func.name, ", ".join(host_arg_expr(a) for a in func.args))
    if func.ret == "void":
        lines.append("    %s;" % call)
    elif func.ret == "ptr":
        # The host call returns a host pointer into the mapped buffer;
        # the guest wants its own address back (see the return below).
        lines.append("    (void)%s;" % call)
    else:
        lines.append("    ret = %s;" % call)
    lines.append("    sweet_fenv_restore(&saved_fenv);")
    lines.append("    sweet_errno_restore(saved_errno);")
    for a in func.args:
        if a.kind == "out_scalar":
            lines.append("    sweet_guest_write(mem, %s, &h_%s, sizeof h_%s);"
                         % (a.name, a.name, a.name))
    if func.ret == "void":
        pass
    elif func.ret == "ptr":
        # The callee returns the guest buffer it was handed (e.g.
        # CC_SHA256 returns md); hand the guest address straight back.
        md = [a for a in func.args if a.kind == "buf" and a.direction in ("out", "inout")]
        lines.append("    return %s;" % (md[-1].name if md else "0"))
    else:
        lines.append("    return ret;")
    lines.append("}")
    lines.append("")
    return "\n".join(lines)


def gen_file(libs, src_name):
    out = []
    out.append("/* Generated by tools/sweet-idl.py from %s — do not edit by hand. */" % src_name)
    out.append("/* S2 mixed-mode stubs (docs/MIXED-MODE.md): each stub runs the */")
    out.append("/* host's native library function for a guest call, translating */")
    out.append("/* guest pointers through the guest-memory mapping. */")
    out.append("")
    out.append("#include \"sweet-stub.h\"")
    for lib in libs:
        if lib.header:
            if lib.guard:
                out.append("#ifdef %s" % lib.guard)
            out.append("#include %s" % lib.header)
            if lib.guard:
                out.append("#endif /* %s */" % lib.guard)
    out.append("")
    for lib in libs:
        if lib.guard:
            out.append("#ifdef %s" % lib.guard)
        for func in lib.funcs:
            out.append(gen_stub(func))
        if lib.guard:
            out.append("#endif /* %s */" % lib.guard)
    out.append("/* Registry: the fork's PLT hook looks a guest call up here. */")
    out.append("const SweetStubEntry sweet_stub_table[] = {")
    for lib in libs:
        if lib.guard:
            out.append("#ifdef %s" % lib.guard)
        for func in lib.funcs:
            out.append("    { \"%s\", \"%s\", (SweetStubFn)sweet_stub_%s },"
                       % (func.name, lib.name, func.name))
        if lib.guard:
            out.append("#endif /* %s */" % lib.guard)
    out.append("    { NULL, NULL, NULL },")
    out.append("};")
    out.append("")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Generate S2 mixed-mode marshalling stubs from an IDL file.")
    ap.add_argument("idl", help="IDL file describing the library functions")
    ap.add_argument("-o", "--output", help="write generated C here (default: stdout)")
    ap.add_argument("--list", action="store_true",
                    help="print the functions and exit without generating")
    ap.add_argument("--check", action="store_true",
                    help="parse and validate the IDL only")
    args = ap.parse_args(argv)

    try:
        libs, funcs = parse_idl(args.idl)
    except IDLError as e:
        print("sweet-idl: %s" % e, file=sys.stderr)
        return 2
    except OSError as e:
        print("sweet-idl: cannot read %s: %s" % (args.idl, e), file=sys.stderr)
        return 1

    if args.check:
        print("sweet-idl: %s OK — %d function(s) in %d librar(ies)"
              % (args.idl, len(funcs), len(libs)))
        return 0
    if args.list:
        for lib in libs:
            for func in lib.funcs:
                print("%s: %s %s(%s)" % (
                    lib.name, func.ret, func.name,
                    ", ".join("%s %s" % (
                        a.ctype if a.kind == "scalar" else a.kind, a.name)
                        for a in func.args)))
        return 0

    text = gen_file(libs, os.path.basename(args.idl))
    if args.output:
        try:
            with open(args.output, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except OSError as e:
            print("sweet-idl: cannot write %s: %s" % (args.output, e),
                  file=sys.stderr)
            return 1
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

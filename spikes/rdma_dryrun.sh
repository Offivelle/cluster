#!/bin/zsh
# Risk test (e), part 2: Apple's RDMA driver from the Kernel Debug Kit, plus Orchard's
# helper, link against this Mac's own kernel. Nothing is installed and no setting changes.
# Usage: spikes/rdma_dryrun.sh <Kernel_Debug_Kit .dmg> [helper .kext]
# Unpacks the kit into a scratch folder (never runs its installer), checks Apple's two RDMA
# extensions are there, are arm64e, and are signed by Apple, then asks kmutil whether all
# three link. Prints one PASS/FAIL line per check.
dmg=${1:?usage: rdma_dryrun.sh <kit.dmg> [helper.kext]}
helper=${2:-${0:A:h:h}/rdma-unlock/build/OrchardRDMAUnlock.kext}
# Not the user's temporary folder: kmutil cannot read it on every Mac.
work=${0:A:h}/results/rdma-unlock/dryrun
fails=0
check() { if eval "$2" >/dev/null 2>&1; then print "PASS  $1"; else print "FAIL  $1"; fails=$((fails+1)); fi }

rm -rf $work; mkdir -p $work/mnt
build=$(sw_vers -buildVersion)
check "kit is for this Mac's build ($build)" "[[ ${dmg:t} == *${build}* ]]"
print "kit sha256: $(shasum -a 256 $dmg | cut -d' ' -f1)"

hdiutil attach -nobrowse -readonly -mountpoint $work/mnt $dmg >/dev/null || { print "FAIL  could not open the kit"; exit 1; }
pkg=$(print -l $work/mnt/*.pkg | head -1)
pkgutil --expand-full $pkg $work/kit >/dev/null
hdiutil detach $work/mnt >/dev/null
check "kit unpacked" "[[ -d $work/kit ]]"

kexts=$(find $work/kit -type d -name Extensions -path "*/System/Library/Extensions" -not -path "*/Contents/*" | head -1)
print "extensions folder: ${kexts#$work/}"
for name in AppleThunderboltRDMA IORDMAFamily; do
  k=$kexts/$name.kext
  bin=$k/Contents/MacOS/$name
  check "$name present with code" "[[ -f $bin ]]"
  check "$name has arm64e" "lipo -archs $bin | grep -qw arm64e"
  check "$name code signed by Apple" "codesign -dvv $k 2>&1 | grep -q 'Authority=macOS Software Signing'"
  print "      $name $(plutil -extract CFBundleVersion raw $k/Contents/Info.plist 2>/dev/null) sha256 $(shasum -a 256 $bin 2>/dev/null | cut -d' ' -f1)"
done

# The kit ships these folders without their seal file. macOS keeps a code-less copy of
# AppleThunderboltRDMA.kext that has the seal: Apple's code must fit it unmodified.
stub=/System/Library/Extensions/AppleThunderboltRDMA.kext
a=$work/assembled/AppleThunderboltRDMA.kext/Contents
mkdir -p $a/_CodeSignature $a/MacOS
cp $stub/Contents/Info.plist $stub/Contents/version.plist $a/
cp $stub/Contents/_CodeSignature/CodeResources $a/_CodeSignature/
cp $kexts/AppleThunderboltRDMA.kext/Contents/MacOS/AppleThunderboltRDMA $a/MacOS/
check "kit's Info.plist identical to this Mac's" "cmp -s $kexts/AppleThunderboltRDMA.kext/Contents/Info.plist $stub/Contents/Info.plist"
check "kit's code matches the seal Apple installed on this Mac" \
  "! codesign --verify $work/assembled/AppleThunderboltRDMA.kext 2>&1 | grep -q -E 'modified|failed|not signed'"
check "Thunderbolt 5 check is inside Apple's driver" \
  "strings $kexts/AppleThunderboltRDMA.kext/Contents/MacOS/AppleThunderboltRDMA | grep -q isSupportedThunderboltSpeed"

out=$work/libraries.txt
kmutil libraries -p $kexts/IORDMAFamily.kext -p $kexts/AppleThunderboltRDMA.kext -p $helper > $out 2>&1
code=$?
check "all three link against this kernel (kmutil exit $code)" "[[ $code == 0 ]]"
# Each name is listed with where it was found; "in multiple" means two system parts offer
# it, which is harmless. Anything else without a source is missing.
unresolved=$(grep -E "^\s\s+\S" $out | grep -v -E " in /| in multiple:|^\s+/|For extension" | wc -l | tr -d ' ')
check "no missing names ($unresolved)" "[[ $unresolved == 0 ]]"
check "our helper has no duplicate names" \
  "! awk '/For extension dev.orchard/{f=1;next} /For extension/{f=0} f' $out | grep -q 'in multiple'"
print "kmutil output: $out"
print "kit kept unpacked in: $work/kit"
print "$fails check(s) failed"
exit $(( fails > 0 ))

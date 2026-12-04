# Optional bounded subprocess supervisor. The installer can fall back without Perl.
use strict;
use warnings;
use POSIX qw(dup2 setpgid _exit);

my ($seconds, $channel, @command) = @ARGV;
my $pid = open(my $output, '-|');
exit 1 unless defined $pid;
if (!$pid) {
    defined(setpgid(0, 0)) or _exit(1);
    open STDIN, '<', '/dev/null' or _exit(1);
    open STDERR, '>', '/dev/null' or _exit(1);
    if ($channel eq 'fd3') {
        defined(dup2(fileno(STDOUT), 3)) or _exit(1);
        open STDOUT, '>', '/dev/null' or _exit(1);
    }
    exec @command or _exit(127);
}
setpgid($pid, $pid);
sub stop {
    my ($status) = @_;
    kill 'KILL', -$pid, $pid;
    close $output;
    exit $status;
}
$SIG{ALRM} = sub { stop(124) };
$SIG{INT} = sub { stop(130) };
$SIG{TERM} = sub { stop(143) };
alarm($seconds);
my $result = '';
while (1) {
    my $size = sysread($output, my $chunk, 4096);
    stop(1) unless defined($size) && length($result) + $size <= 4096;
    last unless $size;
    $result .= $chunk;
}
my $ok = close $output;
alarm(0);
kill 'KILL', -$pid;
exit 1 unless $ok && $result !~ /\x00/;
print $result;

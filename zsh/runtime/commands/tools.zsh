if (( $+commands[docker] )); then
	docker-clean-unused()
	{
		print "Starting procedure for cleaning all unused docker environment,"
		local answer=""
		vared -p "Are you sure[y/N]? " answer
		if [[ ${answer} != "y" && ${answer} != "Y" ]]; then
			return 0
		fi

		docker system prune --force --all --volumes
	}

	docker-clean-all()
	{
		print "Starting procedure for removing all docker environment,"
		local answer=""
		vared -p "Are you sure[y/N]? " answer
		if [[ ${answer} != "y" && ${answer} != "Y" ]]; then
			return 0
		fi

		local list_container=$(docker container ls -a -q)
		if [[ ! -z "${list_container[@]}" ]]; then
			docker stop $(local IFS=" "; echo "${list_container[@]}")
		fi

		docker system prune --force --all --volumes
	}
fi

if (( $+commands[btrfs] )); then
	btrfs-optimize()
	{
		print "Starting btrfs defragmentation..."
		sudo btrfs filesystem defragment -r -f / 2> /dev/null
		print "Starting btrfs rebalancing..."
		sudo btrfs balance start --full-balance /
		print "Done."
	}
fi

if [[ -f /usr/bin/vmware-config-tools.pl ]]; then
	function vmware-tools-reconfigure()
	{
		sudo vmware-config-tools.pl --clobber-kernel-modules=vmblock,vmhgfs,vmmemctl,vmxnet,vmci,vsock,vmsync,pvscsi,vmxnet3,vmwsvga --default
	}
fi

return 0

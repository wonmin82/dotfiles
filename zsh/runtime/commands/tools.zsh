if (( $+commands[docker] )); then
	function clean-docker-unused()
	{
		if (( $# )); then
			print -ru2 -- 'Usage: clean-docker-unused'
			return 2
		fi
		print "Starting procedure for cleaning all unused docker environment,"
		local answer=""
		vared -p "Are you sure[y/N]? " answer
		if [[ ${answer} != "y" && ${answer} != "Y" ]]; then
			return 0
		fi

		docker system prune --force --all --volumes
	}

	function clean-docker-all()
	{
		if (( $# )); then
			print -ru2 -- 'Usage: clean-docker-all'
			return 2
		fi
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

return 0

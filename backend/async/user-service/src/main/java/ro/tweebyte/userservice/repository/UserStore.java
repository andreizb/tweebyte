/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.userservice.repository;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.data.domain.Pageable;

import ro.tweebyte.userservice.entity.UserEntity;

/**
 * User persistence operations used by the HTTP services, compensation paths and media cleanup.
 *
 * @author Tweebyte contributors
 */
public interface UserStore {

	<S extends UserEntity> S save(S user);

	void delete(UserEntity user);

	void deleteById(UUID id);

	Optional<UserEntity> findById(UUID id);

	List<UserEntity> findAllById(Iterable<UUID> ids);

	boolean existsByEmail(String email);

	boolean existsByEmailAndIdNot(String email, UUID id);

	boolean existsByUserName(String userName);

	boolean existsByUserNameAndIdNot(String userName, UUID id);

	Optional<UserEntity> findByEmail(String email);

	Optional<UserEntity> findByUserName(String userName);

	List<UserEntity> searchUsers(String query, Pageable page);

	List<UUID> findReferencedProfilePictureIds();

}
